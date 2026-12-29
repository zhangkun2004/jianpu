"""公开 Win32 客户区消息、唯一进程与控件布局；支持受保护的真实鼠标输入。"""
import ctypes as C
from ctypes import wintypes as W
import os
import time
from dataclasses import dataclass
from collections.abc import Callable

from suona_score import Stopped


class ControllerCover(Stopped):
    """Transient only during start: our own window still overlaps the selected target."""
from suona_rail_live import RailAdapter, visible_gray

# Single observed PC installation/layout, independent of any player configuration.
GAME_ADAPTERS = (RailAdapter(),)
UNSUPPORTED = '当前没有适配的游戏窗口，仅可预演。'
KNOWN_CAPTURE_OVERLAY_CLASSES = frozenset(('DT','CEF-OSC-WIDGET','XamlWindow'))

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000


class MouseInput(C.Structure):
    _fields_ = [
        ('dx', C.c_long), ('dy', C.c_long), ('mouseData', W.DWORD),
        ('dwFlags', W.DWORD), ('time', W.DWORD), ('dwExtraInfo', C.c_size_t),
    ]


class InputUnion(C.Union):
    _fields_ = [('mi', MouseInput)]


class InputEvent(C.Structure):
    _anonymous_ = ('data',)
    _fields_ = [('type', W.DWORD), ('data', InputUnion)]


def select_adapter(adapters, identity):
    matches = [a for a in adapters if a.matches(identity)]
    if len(matches) != 1: raise ValueError('目标窗口不是可验证的受支持游戏主窗。' if not matches else '目标适配器不唯一，未发送输入。')
    return matches[0]


@dataclass(frozen=True)
class ControlLayout:
    """Developer-supplied semantic IDs, never inferred from child order or positions.

    matches must establish a trusted build/instance, independent of captions and control IDs.
    The separate fixture supplies its exact child instance; it is not a production adapter.
    """
    matches: Callable[["Identity"], bool]
    panel_id: int
    note_ids: tuple  # (pitch, native control ID)
    discovery_image: str | None = None  # only the isolated test harness supplies this

    def layout(self, win, target):
        required = dict(self.note_ids)
        if (not required or len(required) != len(self.note_ids) or not set(required) <= set(range(1,8))
                or len(set(required.values()) | {self.panel_id}) != len(required)+1):
            raise ValueError('内部音区定义缺失或有歧义')
        wanted = {self.panel_id, *required.values()}
        by_id = {}; areas = []
        for code, hwnd, rect in win.public_controls(target, wanted):
            x0,y0,x1,y1 = rect
            if not (0 <= x0 < x1 <= target.box[2] and 0 <= y0 < y1 <= target.box[3]):
                raise ValueError('面板控件超出可见客户区')
            if code in by_id or any(x0 < r and x1 > l and y0 < b and y1 > t for l,t,r,b in areas):
                raise ValueError('音区标识重复或控件重叠')
            areas.append(rect); center = ((x0+x1)//2, (y0+y1)//2)
            if win.point(target, target.screen(center)) != hwnd: raise ValueError('音区控件被遮挡或命中对象不符')
            by_id[code] = center
        if self.panel_id not in by_id: raise ValueError('未识别到此版本的唢呐面板')
        missing = [n for n,k in required.items() if k not in by_id]
        if missing: raise ValueError('音区布局不完整，缺少音 ' + ', '.join(map(str,missing)))
        return {n:by_id[k] for n,k in required.items()}


def api(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


def stamp_path(path):
    return os.path.normcase(os.path.realpath(path))


def pack_point(x, y):
    if not (0 <= x <= 32767 and 0 <= y <= 32767):
        raise ValueError('目标客户区消息坐标超出范围')
    return x | (y << 16)


def post_button(u, hwnd, lp, down):
    if not u.PostMessageW(hwnd, 0x201 if down else 0x202, int(down), lp):
        raise OSError(f'窗口按放消息被拒绝（Win32={C.get_last_error()}），不改用全局输入')


@dataclass(frozen=True)
class Identity:
    hwnd: int
    pid: int
    tid: int
    birth: int
    exe: str
    cls: str


class ProcessEntry(C.Structure):
    _fields_ = [('size', W.DWORD), ('usage', W.DWORD), ('pid', W.DWORD), ('heap', C.c_size_t),
                ('module', W.DWORD), ('threads', W.DWORD), ('parent', W.DWORD), ('priority', W.LONG),
                ('flags', W.DWORD), ('name', W.WCHAR * 260)]


class MonitorInfo(C.Structure):
    _fields_=[('size',W.DWORD),('screen',W.RECT),('work',W.RECT),('flags',W.DWORD)]


class GuiThreadInfo(C.Structure):
    _fields_=[('size',W.DWORD),('flags',W.DWORD)]+[(name,W.HWND) for name in
              ('active','focus','capture','menu','moving','caret')]+[('caret_rect',W.RECT)]


class NativeEvidence:
    rail_gray = visible_gray
    def native_init(self):
        self.k = C.WinDLL('kernel32', use_last_error=True)
        api(self.k, 'OpenProcess', W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
        api(self.k, 'CloseHandle', W.BOOL, W.HANDLE)
        api(self.k, 'QueryFullProcessImageNameW', W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD))
        api(self.k, 'GetProcessTimes', W.BOOL, W.HANDLE, *([C.POINTER(W.FILETIME)]*4))
        api(self.k, 'CreateToolhelp32Snapshot', W.HANDLE, W.DWORD, W.DWORD)
        for fn in ('Process32FirstW', 'Process32NextW'):
            api(self.k, fn, W.BOOL, W.HANDLE, C.POINTER(ProcessEntry))
        api(self.u, 'GetClassNameW', C.c_int, W.HWND, W.LPWSTR, C.c_int)
        api(self.u, 'GetWindowTextW', C.c_int, W.HWND, W.LPWSTR, C.c_int)
        api(self.u, 'PostMessageW', W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        api(self.u, 'GetForegroundWindow', W.HWND)
        api(self.u, 'GetCursorPos', W.BOOL, C.POINTER(W.POINT))
        api(self.u, 'GetSystemMetrics', C.c_int, C.c_int)
        api(self.u, 'SendInput', W.UINT, W.UINT, C.POINTER(InputEvent), C.c_int)
        api(self.u, 'GetWindowDpiAwarenessContext', C.c_void_p, W.HWND)
        api(self.u, 'GetAwarenessFromDpiAwarenessContext', C.c_int, C.c_void_p)
        self.enum_cb = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        api(self.u, 'EnumWindows', W.BOOL, self.enum_cb, W.LPARAM)
        api(self.u,'GetWindow',W.HWND,W.HWND,W.UINT)
        api(self.u,'ShowWindowAsync',W.BOOL,W.HWND,C.c_int)
        api(self.u,'SetForegroundWindow',W.BOOL,W.HWND)
        api(self.u,'GetGUIThreadInfo',W.BOOL,W.DWORD,C.POINTER(GuiThreadInfo))
        api(self.u, 'EnumChildWindows', W.BOOL, W.HWND, self.enum_cb, W.LPARAM)
        api(self.u, 'GetDlgCtrlID', C.c_int, W.HWND)
        api(self.u, 'GetWindowRect', W.BOOL, W.HWND, C.POINTER(W.RECT))
        api(self.u,'MonitorFromWindow',W.HANDLE,W.HWND,W.DWORD)
        api(self.u,'GetMonitorInfoW',W.BOOL,W.HANDLE,C.POINTER(MonitorInfo))
        self.shcore=C.WinDLL('shcore')
        api(self.shcore,'GetDpiForMonitor',W.LONG,W.HANDLE,C.c_int,C.POINTER(W.UINT),C.POINTER(W.UINT))
        self.dwm=C.WinDLL('dwmapi')
        api(self.dwm,'DwmGetWindowAttribute',W.LONG,W.HWND,W.DWORD,C.POINTER(W.DWORD),W.DWORD)

    def dpi_safe(self,hwnd):
        awareness=self.u.GetAwarenessFromDpiAwarenessContext(self.u.GetWindowDpiAwarenessContext(hwnd))
        if awareness==2: return True
        if awareness not in (0,1) or self.u.GetDpiForWindow(hwnd)!=96: return False
        # A legacy recipient is unambiguous on a single verified 100% monitor only.
        monitor=self.u.MonitorFromWindow(hwnd,0); info=MonitorInfo(C.sizeof(MonitorInfo)); rect=W.RECT()
        dx,dy=W.UINT(),W.UINT()
        return bool(monitor and self.u.GetMonitorInfoW(monitor,C.byref(info)) and self.u.GetWindowRect(hwnd,C.byref(rect))
                    and self.shcore.GetDpiForMonitor(monitor,0,C.byref(dx),C.byref(dy))==0 and dx.value==dy.value==96
                    and info.screen.left<=rect.left<rect.right<=info.screen.right
                    and info.screen.top<=rect.top<rect.bottom<=info.screen.bottom)

    def public_controls(self, target, wanted):
        found, errors = [], []
        def visit(hwnd, _):
            try:
                code = self.u.GetDlgCtrlID(hwnd)
                if code not in wanted or not self.u.IsWindowVisible(hwnd): return True
                pid, rect = W.DWORD(), W.RECT()
                if not (self.u.GetWindowThreadProcessId(hwnd,C.byref(pid)) and pid.value == target.pid
                        and self.u.GetAncestor(hwnd,2) == target.hwnd and self.u.IsWindowEnabled(hwnd)
                        and self.u.GetWindowRect(hwnd,C.byref(rect))): raise ValueError('控件身份或边界不可验证')
                x,y = target.box[:2]
                found.append((code,hwnd,(rect.left-x,rect.top-y,rect.right-x,rect.bottom-y)))
            except Exception as exc:
                errors.append(exc); return False
            return True
        self.u.EnumChildWindows(target.hwnd, self.enum_cb(visit), 0)
        if errors: raise errors[0]
        return found

    def _occlusion_identity(self,target,hwnd,rect):
        """Return identity evidence for a top-level window crossing the rail."""
        pid=W.DWORD(); tid=self.u.GetWindowThreadProcessId(hwnd,C.byref(pid))
        pid_value=pid.value if tid else 0
        cls=C.create_unicode_buffer(256); title=C.create_unicode_buffer(512)
        try: self.u.GetClassNameW(hwnd,cls,len(cls))
        except Exception: pass
        try: self.u.GetWindowTextW(hwnd,title,len(title))
        except Exception: pass
        try: owner=self.u.GetWindow(hwnd,4)  # GW_OWNER
        except Exception: owner=0
        try: root=self.u.GetAncestor(hwnd,2)  # GA_ROOT
        except Exception: root=0
        try: root_owner=self.u.GetAncestor(hwnd,3)  # GA_ROOTOWNER
        except Exception: root_owner=0
        same_pid=bool(pid_value and pid_value==target.pid)
        owned_layer=bool(same_pid and (owner==target.hwnd or root_owner==target.hwnd))
        caption=(title.value or '').replace('\r',' ').replace('\n',' ') or '（空）'
        known_overlay=bool(cls.value in KNOWN_CAPTURE_OVERLAY_CLASSES or
                           'nvidia geforce overlay' in caption.casefold() or
                           'recording toolbar' in caption.casefold())
        detail=(f'遮挡窗口 HWND={hwnd:#x} PID={pid_value or "未知"} 类={cls.value or "未知"} '
                f'标题={caption} 矩形=({rect.left},{rect.top},{rect.right},{rect.bottom}) '
                f'目标PID={target.pid} 同进程={"是" if same_pid else "否"} '
                f'owner={owner or "无"} GA_ROOT={root or "无"} GA_ROOTOWNER={root_owner or "无"} '
                f'目标拥有层={"是" if owned_layer else "否"} '
                f'已知录制覆盖层={"是" if known_overlay else "否"} '
                f'控制器进程={"是" if self.controller_window(hwnd) else "否"}')
        same_process_target_layer=bool(same_pid)
        return owned_layer, known_overlay, detail, same_process_target_layer

    def _target_hit(self,target,hwnd):
        if hwnd==target.hwnd: return True
        pid=W.DWORD()
        try:
            return bool(self.u.GetWindowThreadProcessId(hwnd,C.byref(pid)) and pid.value==target.pid
                        and self.u.GetAncestor(hwnd,2)==target.hwnd)
        except Exception:
            return False

    def _overlay_clickthrough(self,target,sample_points):
        if not sample_points or not hasattr(self,'point'):
            return False, '未提供滑轨采样点或实际 WindowFromPoint 校验不可用'
        try:
            for point in sample_points:
                hit=self.point(target,target.screen(point))
                if not self._target_hit(target,hit):
                    return False, f'采样点 {point} 实际命中 HWND={int(hit):#x}，不属于目标游戏'
        except Exception as exc:
            return False, f'采样点 WindowFromPoint 校验失败：{exc}'
        return True, '全部滑轨采样点仍命中目标游戏或其拥有层'

    def clear_rail(self,target,a,b,*,area='实测竖轨区',sample_points=None):
        """Conservative z-order check with identity evidence for every overlap."""
        left,top=target.screen(a); right,bottom=target.screen(b); got_target=False; reason=None; own=False
        def visit(hwnd,_):
            nonlocal got_target,reason,own
            if hwnd==target.hwnd: got_target=True; return False
            if not self.u.IsWindowVisible(hwnd) or self.u.IsIconic(hwnd): return True
            cloak=W.DWORD()
            if self.dwm.DwmGetWindowAttribute(hwnd,14,C.byref(cloak),C.sizeof(cloak))==0 and cloak.value: return True
            rect=W.RECT()
            if not self.u.GetWindowRect(hwnd,C.byref(rect)):
                reason=f'{area}：上层窗口边界不可读，不能确认无遮挡'; return False
            x0,y0=max(left,rect.left),max(top,rect.top)
            x1,y1=min(right+1,rect.right),min(bottom+1,rect.bottom)
            if x0<x1 and y0<y1:
                l,t=target.box[:2]; owned_layer,known_overlay,identity,same_process_target_layer=self._occlusion_identity(target,hwnd,rect)
                if owned_layer:
                    return True
                # Unity may expose a visible render/input layer in the same
                # process whose owner metadata does not point back to the main
                # window. Treat GA_ROOT==target as a game-owned layer only after
                # every detector sample still hits the verified game tree.
                if same_process_target_layer and sample_points:
                    passed,proof=self._overlay_clickthrough(target,sample_points)
                    if passed: return True
                    reason=(f'{area}被同进程游戏层遮挡，且未证明轨区点击仍归属游戏，交叠客户区 '
                            f'x=[{x0-l},{x1-l}) y=[{y0-t},{y1-t})；{identity}；{proof}')
                    own=self.controller_window(hwnd); return False
                if known_overlay:
                    passed,proof=self._overlay_clickthrough(target,sample_points)
                    if passed: return True
                    reason=(f'{area}被已知录制覆盖层遮挡，且未证明点击穿透，交叠客户区 '
                            f'x=[{x0-l},{x1-l}) y=[{y0-t},{y1-t})；{identity}；{proof}')
                    own=self.controller_window(hwnd); return False
                reason=(f'{area}被遮挡，交叠客户区 x=[{x0-l},{x1-l}) y=[{y0-t},{y1-t})；'
                        f'{identity}')
                own=self.controller_window(hwnd); return False
            return True
        self.u.EnumWindows(self.enum_cb(visit),0)
        if own: raise ControllerCover(f'控制器仍遮挡：{reason}')
        if reason: raise Stopped(reason)
        if not got_target: raise Stopped(f'{area}：未在窗口顺序中找到目标主窗，未采信画面')

    def controller_window(self,hwnd):
        pid=W.DWORD(); return bool(hwnd and self.u.GetWindowThreadProcessId(hwnd,C.byref(pid)) and pid.value==os.getpid())

    def _our_popup(self,hwnd,owner):
        """Only native owned windows of this controller, not every pythonw window."""
        if hwnd==owner or not self.controller_window(owner): return None
        pid=W.DWORD(); tid=self.u.GetWindowThreadProcessId(hwnd,C.byref(pid))
        if not tid or pid.value!=os.getpid() or self.u.GetAncestor(hwnd,3)!=owner: return None  # GA_ROOTOWNER
        parent=self.u.GetWindow(hwnd,4); cls=C.create_unicode_buffer(256)
        if not parent or not self.u.GetClassNameW(hwnd,cls,len(cls)): return None
        return (hwnd,tid,parent,cls.value)

    def hide_owned_popups(self,owner,hidden,skip=()):
        candidates=[]
        def visit(hwnd,_):
            if hwnd not in skip and self.u.IsWindowVisible(hwnd) and not self.u.IsIconic(hwnd):
                token=self._our_popup(hwnd,owner)
                if token: candidates.append(token)
            return True
        if not self.u.EnumWindows(self.enum_cb(visit),0): raise Stopped('无法完整检查控制器附窗')
        for token in candidates:
            if token in hidden or self._our_popup(token[0],owner)!=token: continue
            if self.u.ShowWindowAsync(token[0],0): hidden.append(token)  # SW_HIDE; actual clearance still checked
            else: raise Stopped('本程序附窗未接受隐藏请求')

    def restore_owned_popups(self,owner,hidden):
        for token in reversed(hidden):
            if self._our_popup(token[0],owner)==token:
                self.u.ShowWindowAsync(token[0],8)  # SW_SHOWNA; no foreground request

    def identity(self, hwnd):
        pid = W.DWORD()
        tid = self.u.GetWindowThreadProcessId(hwnd, C.byref(pid))
        if not tid or pid.value == os.getpid(): raise ValueError('不能以控制器或失效窗口为目标')
        ph = self.k.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if not ph: raise ValueError(f'无法查询目标进程（Win32={C.get_last_error()}），不提升权限')
        try:
            path, size = C.create_unicode_buffer(32768), W.DWORD(32768)
            times = [W.FILETIME() for _ in range(4)]
            cls = C.create_unicode_buffer(256)
            if not (self.k.QueryFullProcessImageNameW(ph, 0, path, C.byref(size)) and
                    self.k.GetProcessTimes(ph, *(C.byref(t) for t in times)) and
                    self.u.GetClassNameW(hwnd, cls, len(cls))): raise ValueError('无法验证窗口实例')
            return Identity(hwnd, pid.value, tid, times[0].dwHighDateTime << 32 | times[0].dwLowDateTime,
                            stamp_path(path.value), cls.value)
        finally: self.k.CloseHandle(ph)

    def named_pids(self, image):
        """Snapshot only; never use the current foreground HWND or a title as discovery."""
        snap = self.k.CreateToolhelp32Snapshot(2, 0)
        if snap in (None, C.c_void_p(-1).value): raise ValueError('无法核对游戏实例数量')
        try:
            entry = ProcessEntry(); entry.size = C.sizeof(entry)
            ok = self.k.Process32FirstW(snap, C.byref(entry)); pids = []
            while ok:
                if entry.name.casefold() == os.path.basename(image).casefold() and entry.pid!=os.getpid(): pids.append(entry.pid)
                ok = self.k.Process32NextW(snap, C.byref(entry))
            if C.get_last_error()!=18: raise ValueError('游戏进程列表读取不完整')
            return pids
        finally: self.k.CloseHandle(snap)

    def main_window(self,pid,image,classes=None):
        rows=[]; errors=[]
        def visit(hwnd, _):
            try:
                actual=W.DWORD(); self.u.GetWindowThreadProcessId(hwnd,C.byref(actual))
                if actual.value!=pid or not self.u.IsWindowVisible(hwnd): return True
                cloak=W.DWORD()
                if self.dwm.DwmGetWindowAttribute(hwnd,14,C.byref(cloak),C.sizeof(cloak))==0 and cloak.value: return True
                row=self.identity(hwnd)
                if row.pid!=pid or row.exe!=image: raise ValueError('同名进程不匹配已核实的游戏安装路径')
                if classes and row.cls not in classes: return True
                # Never redirect to a modal/owned popup, nor silently drive its owner.
                if self.u.GetWindow(hwnd,4): raise ValueError('游戏有可见的附属窗口；不能确认主窗可安全起奏')
                if not self.u.IsWindowEnabled(hwnd): raise ValueError('游戏主窗被禁用，可能有对话框')
                rows.append(row)
            except Exception as exc: errors.append(exc); return False
            return True
        ok=self.u.EnumWindows(self.enum_cb(visit),0)
        if errors: raise errors[0]
        if not ok: raise ValueError('不能完整枚举游戏主窗')
        if not rows: raise ValueError('已找到进程，但没有可用游戏主窗')
        if len(rows)!=1: raise ValueError('游戏有多个候选主窗，不选择其中一个')
        return rows[0]

    def discover(self,adapters):
        candidates=[]
        classes={getattr(a,'window_class',None) for a in adapters if getattr(a,'window_class',None)}
        for image in {a.discovery_image for a in adapters if a.discovery_image}:
            pids=self.named_pids(image)
            if not pids: continue
            if len(pids)!=1: raise ValueError('游戏进程不唯一，请只运行一个实例')
            ident=self.main_window(pids[0],image,classes); select_adapter(adapters,ident); candidates.append(ident)
        if not candidates: raise ValueError('没有找到受支持的游戏进程，请先打开游戏')
        if len(candidates)!=1: raise ValueError('存在多个受支持目标，未选择')
        return candidates[0]

    def unique(self, ident):
        if self.named_pids(ident.exe)!=[ident.pid]: raise ValueError('游戏进程不唯一或实例已改变')
        if self.main_window(ident.pid,ident.exe,{ident.cls})!=ident: raise ValueError('游戏主窗实例已改变')

    def request_foreground(self,owner,ident):
        # Called in the user's foreground button callback, before minimizing ourselves.
        if self.u.GetForegroundWindow()!=owner: raise Stopped('控制器已失焦，取消激活')
        self.unique(ident)
        if self.u.GetForegroundWindow()!=owner: raise Stopped('查找期间前台已改变，取消激活')
        if self.identity(ident.hwnd)!=ident: raise Stopped('激活前游戏实例已改变')
        if self.u.IsIconic(ident.hwnd) and not self.u.ShowWindowAsync(ident.hwnd,9):
            raise Stopped('已找到游戏，但系统未接受还原请求')
        if self.identity(ident.hwnd)!=ident: raise Stopped('激活前游戏实例已改变')
        fg=self.u.GetForegroundWindow()
        if fg==ident.hwnd: return
        if fg!=owner: raise Stopped('还原时前台已改变，未请求激活')
        if not self.u.SetForegroundWindow(ident.hwnd) and self.u.GetForegroundWindow()!=ident.hwnd:
            raise Stopped('已找到游戏，但 Windows 拒绝切到前台；未投递，可选一次性 F8')

    def endpoint(self, target, client):
        screen = target.screen(client)
        hwnd = self.point(target, screen)
        # Re-read the same screen point before choosing a child-client lParam.
        # A changing hit is evidence of an overlay race, never a reason to fall
        # back to a guessed root-window coordinate.
        same_point = self.point(target, screen)
        if same_point != hwnd: raise ValueError('同一点 WindowFromPoint 不稳定，未选择根/子窗映射')
        if not self.dpi_safe(hwnd): raise ValueError('无法确认接收控件的 DPI 坐标比例')
        pos = W.POINT(*screen)
        if not self.u.ScreenToClient(hwnd, C.byref(pos)): raise ValueError('不能转换控件客户区坐标')
        rect = W.RECT()
        if not self.u.GetClientRect(hwnd, C.byref(rect)) or not (rect.left <= pos.x < rect.right and rect.top <= pos.y < rect.bottom):
            raise ValueError('音位不在接收控件的客户区内')
        lp = pack_point(pos.x, pos.y)
        if not self.u.ClientToScreen(hwnd, C.byref(pos)) or (pos.x, pos.y) != screen:
            raise ValueError('控件客户区坐标回读不一致')
        basis=('同点 WindowFromPoint 命中根窗，使用根窗客户区坐标' if hwnd==target.hwnd else
               '同点 WindowFromPoint 稳定命中子/后代窗且 GA_ROOT=根窗，保留子窗 ScreenToClient 坐标')
        if not isinstance(getattr(self,'_endpoint_basis',None),dict): self._endpoint_basis={}
        self._endpoint_basis[(hwnd,lp)]=dict(screen=screen,hit=hwnd,basis=basis)
        return self.identity(hwnd), lp

    def endpoint_evidence(self,target,endpoint):
        """Describe the runtime root/child choice without changing the endpoint."""
        obj,lp=endpoint; pos=W.POINT(lp&65535,(lp>>16)&65535)
        if not self.u.ClientToScreen(obj.hwnd,C.byref(pos)):
            raise ValueError('无法读取接收窗口屏幕坐标')
        same=self.u.WindowFromPoint(pos)
        rect=W.RECT(); client=W.RECT()
        if not self.u.GetWindowRect(obj.hwnd,C.byref(rect)) or not self.u.GetClientRect(obj.hwnd,C.byref(client)):
            raise ValueError('无法读取接收窗口矩形')
        owner=self.u.GetWindow(obj.hwnd,4); root=self.u.GetAncestor(obj.hwnd,2); root_owner=self.u.GetAncestor(obj.hwnd,3)
        title=C.create_unicode_buffer(512); self.u.GetWindowTextW(obj.hwnd,title,len(title))
        basis=getattr(self,'_endpoint_basis',{}).get((obj.hwnd,lp),{}).get('basis','未记录端点选择依据')
        if same==obj.hwnd: hit='同点命中实际收件窗'
        else:
            try: hit=f'同点命中 HWND={int(same):#x}'
            except Exception: hit='同点命中不可读取'
        relation='根窗自身' if obj.hwnd==target.hwnd else '子/后代窗（GA_ROOT=游戏根）' if root==target.hwnd else '非目标根关系'
        return (f'收件身份 HWND={obj.hwnd:#x} 类={obj.cls} 标题={title.value or "（空）"} '
                f'owner={owner or "无"} GA_ROOT={root or "无"} GA_ROOTOWNER={root_owner or "无"} '
                f'窗口矩形=({rect.left},{rect.top},{rect.right},{rect.bottom}) '
                f'客户区矩形=({client.left},{client.top},{client.right},{client.bottom}) '
                f'同点 WindowFromPoint={hit} 根窗关系={relation} 选择依据={basis}')

    def thread_capture(self, root, recipient):
        """Read recipient thread's public Win32 mouse-capture state; never SetCapture."""
        info=GuiThreadInfo(C.sizeof(GuiThreadInfo))
        if not self.u.GetGUIThreadInfo(recipient.tid,C.byref(info)): return '不可读取'
        hwnd=info.capture
        if not hwnd: return '无'
        if hwnd==recipient.hwnd: return '接收窗'
        if hwnd==root.hwnd: return '游戏主窗'
        return '非接收窗（不改投）'

    def _recipient(self,root,endpoint,needs_focus):
        obj, lp = endpoint
        if (self.identity(root.hwnd) != root or self.identity(obj.hwnd) != obj or
                self.u.GetAncestor(obj.hwnd, 2) != root.hwnd or obj.pid != root.pid):
            raise Stopped('原接收窗口已失效，不向替代窗口发送')
        if needs_focus and self.u.GetForegroundWindow() != root.hwnd: raise Stopped('游戏已失焦')
        return obj,lp

    def message(self, root, endpoint, down, before_post=None):
        obj,lp=NativeEvidence._recipient(self,root,endpoint,down)
        if before_post: before_post()
        post_button(self.u, obj.hwnd, lp, down)

    def drag_to(self,root,endpoint,before_post=None):
        obj,lp=NativeEvidence._recipient(self,root,endpoint,True)
        if before_post: before_post()
        if not self.u.PostMessageW(obj.hwnd,0x200,1,lp): raise OSError(f'目标拒绝左键拖动消息（Win32={C.get_last_error()}）')

    def endpoint_screen(self, endpoint):
        obj,lp=endpoint
        pos=W.POINT(lp & 65535, (lp >> 16) & 65535)
        if not self.u.ClientToScreen(obj.hwnd,C.byref(pos)):
            raise OSError('无法把音位转换为屏幕坐标')
        return pos.x,pos.y

    def foreground_is(self, root):
        hwnd = root.hwnd if hasattr(root,'hwnd') else int(root)
        return self.u.GetForegroundWindow() == hwnd

    def cursor(self):
        pos=W.POINT()
        if not self.u.GetCursorPos(C.byref(pos)):
            raise OSError('无法读取系统指针位置')
        return pos.x,pos.y

    def _send_input(self, flags, x=0, y=0):
        event=InputEvent()
        event.type=0
        event.mi.dx=int(x); event.mi.dy=int(y); event.mi.mouseData=0
        event.mi.dwFlags=flags; event.mi.time=0; event.mi.dwExtraInfo=0
        sent=self.u.SendInput(1,C.byref(event),C.sizeof(InputEvent))
        if sent != 1:
            raise OSError(f'虚拟鼠标输入被系统拒绝（Win32={C.get_last_error()}）')

    def system_move(self, point):
        x,y=point
        left=self.u.GetSystemMetrics(76); top=self.u.GetSystemMetrics(77)
        width=self.u.GetSystemMetrics(78); height=self.u.GetSystemMetrics(79)
        if width <= 1 or height <= 1 or not (left <= x < left+width and top <= y < top+height):
            raise ValueError('目标屏幕坐标不在虚拟桌面范围内')
        ax=round((x-left)*65535/(width-1)); ay=round((y-top)*65535/(height-1))
        self._send_input(MOUSEEVENTF_MOVE|MOUSEEVENTF_ABSOLUTE|MOUSEEVENTF_VIRTUALDESK,ax,ay)

    def system_button(self, down):
        self._send_input(MOUSEEVENTF_LEFTDOWN if down else MOUSEEVENTF_LEFTUP)

    def system_drag_to(self, point, step_px=3, interval=.01, gain=1.0):
        """Move the held pointer with timed small relative vertical steps."""
        current=self.cursor()
        dy=round((point[1]-current[1])*float(gain))
        self.system_drag_delta(dy,step_px=step_px,interval=interval,gain=1.0)
        # Keep the actual end position for diagnostics. The game cursor is the
        # acceptance signal, so pointer quantization must not abort the A/B test.
        return self.cursor()

    def system_drag_delta(self, dy, step_px=3, interval=.01, gain=1.0):
        """Send a bounded relative vertical delta while the button is held."""
        dy=round(float(dy)*float(gain))
        # The relative events below always send dx=0. Any x difference here
        # comes from absolute-coordinate quantization or an existing pointer
        # offset, not from a requested horizontal note change.
        step=max(2,min(int(step_px),4))
        direction=1 if dy>=0 else -1
        remaining=abs(dy)
        while remaining:
            amount=min(step,remaining)*direction
            self._send_input(MOUSEEVENTF_MOVE,0,amount)
            remaining-=abs(amount)
            if remaining: time.sleep(interval)

    def restore_cursor(self, point, root):
        if point and self.foreground_is(root):
            self.system_move(point)


class WindowMouse:
    def __init__(self, win, ident, pre_down):
        self.win, self.ident, self.pre_down = win, ident, pre_down
        self.held = None
        self.sent = [0,0,0]  # successful queue insertions only: DOWN, MOVE, UP

    def press(self, endpoint, guard):
        self.pre_down(); guard()
        self.win.message(self.ident, endpoint, True)
        self.sent[0]+=1
        self.held = endpoint

    def release(self, guard=None):
        if self.held is not None:
            try:
                if guard: guard()
            finally:
                self.win.message(self.ident, self.held, False)
                self.sent[2]+=1
                self.held = None


class RailMouse(WindowMouse):
    """One DOWN on the observed knob; MOVE with MK_LBUTTON, UP only on articulation/abort."""
    def __init__(self,win,ident,pre_down,gate,cancelled,trace=None,evidence=None):
        super().__init__(win,ident,pre_down); self.gate,self.cancelled=gate,cancelled; self.moved_at=0; self.trace=trace; self.evidence=evidence

    def _trace_posted(self,kind,endpoint,when):
        if not self.trace: return
        evidence=None
        if self.evidence:
            try: evidence=self.evidence(endpoint)
            except Exception as exc: evidence=f'收件身份诊断失败：{exc}'
        self.trace.posted(kind,endpoint,when,dpi=self._dpi(endpoint),evidence=evidence)

    def press(self,endpoint,guard):
        knob=self.pre_down()  # current observation, including after each rest
        if endpoint[0] != knob[0] or (self.held and self.held[0] != endpoint[0]):
            raise Stopped('游标和目标音不属于同一接收窗口')
        if self.held is None:
            guard()
            with self.gate:
                self.cancelled(); self.win.message(self.ident,knob,True,self.cancelled); self.held=knob; self.sent[0]+=1
            self._trace_posted('DOWN',knob,time.monotonic())
        if self.held!=endpoint:
            guard()
            with self.gate:
                self.cancelled(); self.win.drag_to(self.ident,endpoint,self.cancelled); self.held=endpoint; self.moved_at=time.monotonic(); self.sent[1]+=1
            self._trace_posted('MOVE',endpoint,self.moved_at)

    def release(self,guard=None):
        last=self.held
        try: super().release(guard)
        finally:
            if last is not None and self.held is None:
                self.moved_at=0
                self._trace_posted('UP',last,time.monotonic())

    def _dpi(self,endpoint):
        try:
            dpi=self.win.u.GetDpiForWindow(endpoint[0].hwnd)
            return dpi if isinstance(dpi,int) and dpi > 0 else None
        except Exception:
            return None


class SystemRailMouse(RailMouse):
    """Real system mouse path for the verified foreground game only."""
    def __init__(self,win,ident,pre_down,gate,cancelled,trace=None,evidence=None,gain=1.0,observe_knob=None,diagnostic=None):
        super().__init__(win,ident,pre_down,gate,cancelled,trace,evidence)
        self.gain=float(gain)
        self.observe_knob=observe_knob
        self.diagnostic=diagnostic
        self.saved_cursor=None
        self.rail_x=None

    def _correct_visual_residual(self, endpoint, guard):
        """Use bounded visual feedback to remove SendInput under-travel."""
        if self.observe_knob is None:
            return
        target_y=self._vertical_screen(endpoint)[1]
        for _ in range(4):
            time.sleep(.02)
            try:
                actual=self.observe_knob()
            except Exception:
                return
            if actual is None or actual[0] != endpoint[0]:
                return
            actual_y=self._vertical_screen(actual)[1]
            residual=target_y-actual_y
            if abs(residual) <= 4:
                return
            # A large residual is more likely a stale frame or a changed rail.
            # Leave the normal guard/panel path to stop instead of guessing.
            if abs(residual) > 96:
                return
            if self.diagnostic:
                self.diagnostic(f'视觉补偿 | 目标y={target_y:g} 实测y={actual_y:g} 残差={residual:g}px')
            guard()
            with self.gate:
                self.cancelled()
                self.win.system_drag_delta(residual,step_px=3,interval=.005)

    def _vertical_screen(self, endpoint):
        x,y=self.win.endpoint_screen(endpoint)
        if self.rail_x is None:
            self.rail_x=x
        elif abs(x-self.rail_x)>1:
            raise Stopped('唢呐轨道只允许竖直移动，拒绝横向输入')
        return self.rail_x,y

    def press(self,endpoint,guard):
        knob=self.pre_down()
        if endpoint[0] != knob[0] or (self.held and self.held[0] != endpoint[0]):
            raise Stopped('游标和目标音不属于同一接收窗口')
        if self.held is None:
            guard()
            with self.gate:
                self.cancelled()
                if self.saved_cursor is None: self.saved_cursor=self.win.cursor()
                try:
                    self.win.system_move(self._vertical_screen(knob))
                    self.win.system_button(True)
                    time.sleep(.04)
                except Exception:
                    self.win.restore_cursor(self.saved_cursor,self.ident)
                    self.saved_cursor=None
                    self.rail_x=None
                    raise
                self.held=knob; self.sent[0]+=1
            self._trace_posted('DOWN',knob,time.monotonic())
        if self.held != endpoint:
            guard()
            with self.gate:
                self.cancelled()
                self.win.system_drag_to(self._vertical_screen(endpoint),step_px=4,interval=.005,gain=self.gain)
                self.held=endpoint; self.sent[1]+=1
                self._correct_visual_residual(endpoint,guard)
                self.moved_at=time.monotonic()
            self._trace_posted('MOVE',endpoint,self.moved_at)

    def release(self,guard=None):
        last=self.held
        try:
            if last is not None and guard: guard()
        finally:
            if last is not None:
                with self.gate:
                    self.win.system_button(False)
                    self.sent[2]+=1
                    self.held=None; self.moved_at=0
                self._trace_posted('UP',last,time.monotonic())
                self.win.restore_cursor(self.saved_cursor,self.ident)
                self.saved_cursor=None
                self.rail_x=None

