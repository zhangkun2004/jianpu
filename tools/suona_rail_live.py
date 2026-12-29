"""One-click PC rail adapter. Uses protected real mouse input on the verified game foreground."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import dataclass
import ntpath
import os
import time


# Exact user-supplied settings screenshot, not a title substring or basename search.
GAME_IMAGE = ntpath.normcase(r'D:\超自然\preternatural\preternatural.exe')

# The screenshot shows one measured vertical rail, top to bottom. The two
# occurrences of the same digit are different pitches and must never collapse
# into one dictionary key. Coordinates are filled from the detected `rows`
# array below, so the unequal gaps in the screenshot are preserved.
PITCH_ORDER = ("1'", 7, 6, 5, 4, 3, 2, 1,
               '7,', '6,', '5,', '4,', '3,', '2,', '1,')


def align_rows_to_knob(rows, knob, *, max_offset=4.0):
    """Align tick-line centers to the detected knob center without equalizing gaps.

    The bright horizontal ridge and the circular knob center can differ by a
    reference pixel because of antialiasing.  At 2560x1440 that becomes a few
    screen pixels.  Use the nearest measured row as the anchor and translate
    every measured row by the same small offset.  Large differences are left
    untouched because they indicate an uncertain detection rather than a
    calibration offset.
    """
    rows = tuple(rows)
    if knob is None or not rows:
        return rows
    nearest = min(rows, key=lambda y: abs(y - knob))
    offset = float(knob) - float(nearest)
    if abs(offset) > max_offset:
        return rows
    return tuple(y + offset for y in rows)


class BitmapHeader(C.Structure):
    _fields_ = [('size', W.DWORD), ('width', W.LONG), ('height', W.LONG), ('planes', W.WORD),
                ('bpp', W.WORD), ('compression', W.DWORD), ('bytes', W.DWORD),
                ('xppm', W.LONG), ('yppm', W.LONG), ('used', W.DWORD), ('important', W.DWORD)]


def binding(lib,name,restype,*args):
    fn=getattr(lib,name); fn.restype=restype; fn.argtypes=args; return fn


def visible_gray(win,target):
    """Read only the complete rail-search region of the verified foreground client."""
    try: import numpy as np
    except ImportError as exc: raise ValueError('轨道识别运行库 NumPy 不可用；未发送输入') from exc
    win.check(target)
    l,t,w,h=target.box; dl,dt,dw,dh=target.desktop
    if not (w>=640 and h>=360 and abs((w/h)/(2558/1438)-1)<.05 and
            dl<=l and dt<=t and l+w<=dl+dw and t+h<=dt+dh):
        raise ValueError('客户区尺寸、比例或可见范围与已验证的宽屏竖轨不符')
    a,b,r,s=search_client_rect(w,h)
    def detector_samples():
        # Before the rail is detected, probe a dense grid over the detector's
        # actual support. A known overlay may be outside this support, but it
        # must never be allowed to hide an unverified slider hit.
        def client(cx,cy): return int((cx+.5)*w/640),int((cy+.5)*h/360)
        return tuple(client(x,y) for x in range(316,555,16) for y in range(67,234,16))
    def clear_search():
        win.clear_rail(target,(a,b),(r-1,s-1),area='轨道搜索区',sample_points=detector_samples())
    clear_search()
    u=win.u
    get=binding(u,'GetDC',W.HDC,W.HWND); release=binding(u,'ReleaseDC',C.c_int,W.HWND,W.HDC)
    dc=get(None)
    if not dc: raise ValueError('无法读取可见桌面')
    try: gray=sample_search_dc(dc,l,t,w,h,np)
    finally: release(None,dc)
    win.check(target); clear_search(); return gray


def search_client_rect(w,h):
    from suona_rail import SEARCH_RECT,W as cw,H as ch
    a,b,r,s=SEARCH_RECT
    return a*w//cw,b*h//ch,(r*w+cw-1)//cw,(s*h+ch-1)//ch


def sample_search_dc(dc,l,t,w,h,np):
    # Crop at the source DC, not after copying someone else's window pixels. Keep
    # the 640x360 client reference system so no receiver-coordinate origin changes.
    from suona_rail import SEARCH_RECT,W as cw,H as ch
    a,b,r,s=search_client_rect(w,h); x,y,right,bottom=SEARCH_RECT
    canvas=np.zeros((ch,cw),np.uint8)
    canvas[y:bottom,x:right]=sample_dc(dc,l+a,t+b,r-a,s-b,np,out_size=(right-x,bottom-y))
    return canvas


def sample_dc(dc,l,t,w,h,np,*,out_size=(640,360)):
    """Identical scaler for foreground screen DC and offline, test-owned frame DC."""
    g=C.WinDLL('gdi32',use_last_error=True)
    create=binding(g,'CreateCompatibleDC',W.HDC,W.HDC); delete=binding(g,'DeleteDC',W.BOOL,W.HDC)
    dib=binding(g,'CreateDIBSection',W.HBITMAP,W.HDC,C.POINTER(BitmapHeader),W.UINT,C.POINTER(C.c_void_p),W.HANDLE,W.DWORD)
    select=binding(g,'SelectObject',W.HANDLE,W.HDC,W.HANDLE); dispose=binding(g,'DeleteObject',W.BOOL,W.HANDLE)
    stretch=binding(g,'StretchBlt',W.BOOL,W.HDC,C.c_int,C.c_int,C.c_int,C.c_int,W.HDC,C.c_int,C.c_int,C.c_int,C.c_int,W.DWORD)
    mode=binding(g,'SetStretchBltMode',C.c_int,W.HDC,C.c_int)
    origin=binding(g,'SetBrushOrgEx',W.BOOL,W.HDC,C.c_int,C.c_int,C.POINTER(W.POINT))
    flush=binding(g,'GdiFlush',W.BOOL)
    mem=bmp=old=None; ptr=C.c_void_p()
    try:
        if dc: mem=create(dc)
        ow,oh=out_size
        header=BitmapHeader(C.sizeof(BitmapHeader),ow,-oh,1,32)
        if mem: bmp=dib(dc,C.byref(header),0,C.byref(ptr),None,0)
        if bmp: old=select(mem,bmp)
        if not (old and ptr.value and mode(mem,4) and origin(mem,0,0,None) and
                stretch(mem,0,0,ow,oh,dc,l,t,w,h,0x40CC0020) and flush()):
            raise ValueError('可见客户区采集失败；仅支持可读取的前台画面')
        bgra=np.frombuffer(C.string_at(ptr,ow*oh*4),np.uint8).reshape(oh,ow,4).astype(np.uint16)
        gray=((29*bgra[:,:,0]+150*bgra[:,:,1]+77*bgra[:,:,2]+128)>>8).astype(np.uint8)
    finally:
        if old: select(mem,old)
        if bmp: dispose(bmp)
        if mem: delete(mem)
    return gray


@dataclass(frozen=True)
class RailState:
    points: dict
    knob: tuple


class RailAdapter:
    rail_drag=True
    window_class='UnityWndClass'
    input_mode=os.environ.get('SUONA_INPUT_MODE','system').casefold()
    input_gain=1.6
    discovery_image=GAME_IMAGE

    def matches(self,ident):
        return ntpath.normcase(ident.exe)==GAME_IMAGE and ident.cls=='UnityWndClass'

    def observe(self,win,target,*,probe=None):
        begin=time.monotonic()
        try: gray=win.rail_gray(target)
        except Exception:
            if probe: probe.missing(begin,time.monotonic())
            raise
        end=time.monotonic()
        try: from suona_rail import detect
        except ImportError as exc: raise ValueError('轨道识别运行库不可用') from exc
        rail=detect(gray)
        if rail is None or rail[2] is None:
            if probe: probe.observe(gray,rail,begin,end)
            if rail is None: raise ValueError('未识别到唯一完整的唢呐竖轨及 15 条刻度，游标读数缺失')
            raise ValueError('竖轨刻度存在，但未识别到唯一圆形游标，读数缺失')
        x,rows,knob=rail; w,h=target.box[2:]
        def client(cx,cy): return int((cx+.5)*w/640),int((cy+.5)*h/360)
        # Center of each measured pixel, never guessed equidistant ticks. Inspect the
        # rail, labels and knob for foreign windows; the actual drag must have one recipient.
        center=client(x,knob)
        samples=[center]
        for i,y in enumerate(rows):
            samples.extend((client(x,y),client(x+(39 if i in (0,7,14) else 23),y)))
        samples.extend((client(x-4,knob),client(x+4,knob)))
        try:
            win.clear_rail(target,client(x-9,min(rows[0],knob)-8),client(x+49,max(rows[-1],knob)+8),sample_points=tuple(samples))
            hit=win.point(target,target.screen(center))
            for i,y in enumerate(rows):
                if win.point(target,target.screen(client(x,y)))!=hit: raise ValueError('竖轨被分隔或遮挡')
                win.point(target,target.screen(client(x+(39 if i in (0,7,14) else 23),y)))
            for dx in (-4,4): win.point(target,target.screen(client(x+dx,knob)))
            win.check(target)
        except Exception:
            if probe: probe.missing(begin,end)
            raise
        if probe: probe.observe(gray,rail,begin,end)
        mapped_rows = align_rows_to_knob(rows, knob)
        if len(mapped_rows) != len(PITCH_ORDER) or any(a >= b for a,b in zip(mapped_rows,mapped_rows[1:])):
            raise ValueError('检测到的 15 个音位顺序或数量异常，未建立音名映射')
        return RailState({n:client(x,y) for n,y in zip(PITCH_ORDER,mapped_rows)},center)

    def layout(self,win,target): return self.observe(win,target).points

