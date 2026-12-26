"""Per-play rail feedback evidence. Auxiliary matches never authorize input."""
import time
from collections import deque


class RingProbe:
    """Correlate a 19-row brightness profile from columns outside the primary detector's bands.

    Reference is seeded once from the first recognized knob. Neither the desired pitch nor
    requested destination is an input. A best match is only a candidate, not a measurement
    of game state. No screen frame is retained.
    """
    def __init__(self):
        self.ref=None; self.geometry=None

    def candidate(self,gray,rail):
        import numpy as np
        if rail is None: return None
        self.geometry=(rail[0],rail[1][0],rail[1][-1])
        x,top,bottom=self.geometry
        profile=gray[:,[x-6,x-5,x+5,x+6]].mean(axis=1)
        if self.ref is None:
            if rail is None or rail[2] is None: return None
            y=round(rail[2]); ref=profile[y-9:y+10]; ref=ref-ref.mean(); norm=np.linalg.norm(ref)
            if norm>0: self.ref=ref/norm
            return None
        lo=max(9,top-12); hi=min(len(profile)-10,bottom+12)
        views=np.lib.stride_tricks.sliding_window_view(profile[lo-9:hi+10],19)
        centered=views-views.mean(axis=1,keepdims=True)
        scores=(centered@self.ref)/np.maximum(np.linalg.norm(centered,axis=1),1e-9)
        best=int(np.argmax(scores)); others=scores[np.abs(np.arange(len(scores))-best)>9]
        return lo+best, float(scores[best]), float(scores[best]-max(others))


class RailTrace:
    """Bounded, in-memory measurements; no retries or input from this class."""
    def __init__(self,target,endpoints,write,*,root_identity=None,transport='postmessage'):
        self.target=target; self.endpoints=endpoints; self.write=write; self.probe=RingProbe()
        self.root_identity=root_identity; self.transport=transport; self.last_requested=None
        self.t0=time.monotonic(); self.last=None; self.move=None; self.moves=0; self.last_report=None
        self.down=None; self.first_report=None; self.last_up=None; self.grab=None; self.recv_dpi={}; self.last_held_time=None; self.thread_capture='未知'
        self.actions=deque(maxlen=64)

    def observe(self,gray,rail,begin,end):
        w,h=self.target.box[2:]; aux=self.probe.candidate(gray,rail)
        point=None if rail is None or rail[2] is None else (int((rail[0]+.5)*w/640),int((rail[2]+.5)*h/360))
        hint=(int((aux[0]+.5)*h/360),*aux[1:]) if aux else None
        self.last=(begin,end,point,hint)
        if self.move: self.add(self.last)

    def add(self,sample):
        m=self.move; m['count']+=1
        if len(m['head'])<6: m['head'].append(sample)
        else: m['tail'].append(sample)
        if sample[2] is not None:
            y=sample[2][1]; m['seen']+=1; m['lo']=min(m['lo'],y); m['hi']=max(m['hi'],y)
            if abs(y-m['dest'][1])<=self.target.box[3]/120: m['near']+=1

    def missing(self,begin,end):
        self.last=(begin,end,None,None)
        if self.move: self.add(self.last)

    def posted(self,kind,ep,when,*,dpi=None,evidence=None):
        # Called only after the real sender's identity, pid and GA_ROOT checks and successful queue insertion.
        obj,lp=ep
        if isinstance(dpi,int) and dpi > 0: self.recv_dpi[obj.hwnd]=dpi
        dest=(self.grab if kind=='DOWN' else self.last_requested if kind=='UP' else
              next(p for p,val in self.endpoints.items() if val==ep))
        screen=self.target.screen(dest) if dest is not None else None
        relation='主窗自身' if obj.hwnd==self.target.hwnd else '子/后代窗（GA_ROOT=游戏根）'
        recv=(f'根客户区请求={dest} → 屏幕={screen} → {relation} HWND={obj.hwnd:#x} 类={obj.cls} '
              f'PID={obj.pid}（与根同进程已核验） DPI={self.recv_dpi.get(obj.hwnd) or "未知"} 接收客户区=({lp&65535},{(lp>>16)&65535})')
        if evidence: recv += '；' + evidence
        self.actions.append(f'{kind} HWND={obj.hwnd:#x} 类={obj.cls} PID={obj.pid} '
                            f'接收客户区=({lp&65535},{(lp>>16)&65535})')
        self.last_requested=None if kind=='UP' else dest
        stamp=f'+{(when-self.t0)*1000:.0f}ms'
        sent_label='已发送系统输入' if self.transport=='system' else '已入队'
        if kind=='UP':
            self.seal(); self.last_up=f'{stamp} 最近成功 UP wParam=0 {sent_label} | {recv}（释放位置非游标读数）'; self.last_held_time=None; return
        start=self.last[2] if self.last else None
        if kind=='DOWN':
            self.last_held_time=when
            if self.down is None:
                self.down=f'{stamp} DOWN wParam=1 {sent_label} | 起奏实测游标(游戏客户区)={self.grab} | {recv} | 发送前线程Capture={self.thread_capture}'; self.write(self.down)
            return
        self.seal(); self.moves+=1
        self.move=dict(index=self.moves,when=when,start=start,dest=dest,count=0,seen=0,near=0,lo=float('inf'),hi=-float('inf'),head=[],tail=deque(maxlen=2),
                       command=f'{stamp} MOVE #{self.moves} MK_LBUTTON=1 {sent_label} | 距上条按住消息 {(when-self.last_held_time)*1000:.0f}ms | 起点实测={start} → 请求(游戏客户区)={dest} | {recv} | 发送前线程Capture={self.thread_capture}')
        self.last_held_time=when
        if self.moves==1: self.write(self.move['command'])

    def reason(self):
        m=self.move; tol=self.target.box[3]/120
        if not m or not m['seen']: return '无有效主检测读数，无法判定是否拖动'
        context = f' [samples={m["seen"]}/{m["count"]}, start_y={m["start"][1] if m["start"] else "?"}, dest_y={m["dest"][1]}]'
        if m['near']: return '曾测到目标附近，随后偏离' + context
        if m['seen']<2: return '有效采样不足以判定移动趋势' + context
        if self.last and self.last[2] and self.last[3] and abs(self.last[2][1]-self.last[3][0])>tol:
            return '主检测与外缘模板候选位置不一致，不能据此断言游戏忽略拖动' + context
        if m['start'] and max(abs(m['lo']-m['start'][1]),abs(m['hi']-m['start'][1]))<=tol:
            return '主检测持续在起点附近，不能区分游戏未响应与画面未更新' + context
        return '实测游标偏离起点，但未在核验时到达目标容差' + context
    def seal(self):
        m=self.move
        if not m: return
        def fmt(s):
            b,e,p,hint=s; y=str(p[1]) if p else '缺失'; aux=f'{hint[0]}(r={hint[1]:.2f},差={hint[2]:.2f})' if hint else '无'
            return f'{(b-m["when"])*1000:.0f}~{(e-m["when"])*1000:.0f}:{y}/{aux}'
        samples=m['head']+list(m['tail']); sample_text='; '.join(map(fmt,samples)) or '无'
        self.last_report=(m['index'],m['command'],f'视觉 #{m["index"]} | 实测 {m["seen"]}/{m["count"]}，在容差内 {m["near"]}，容差 ±{self.target.box[3]/120:g}px；'
                          f'采集起止ms:主检测y/外缘模板候选y（相关系数及与次峰差） {sample_text}')
        if m['index']==1: self.write(self.last_report[2]); self.first_report=self.last_report
        self.move=None

    def finish(self):
        self.seal()
        if self.last_report and self.last_report[0]!=1:
            self.write(self.last_report[1]); self.write(self.last_report[2])
        if self.last_up: self.write(self.last_up)
        cls=self.root_identity.cls if self.root_identity is not None else '未记录'
        lines=[f'本次游戏根 HWND={self.target.hwnd:#x} 类={cls} PID={self.target.pid} 客户区={self.target.box[2:]} 屏幕原点={self.target.box[:2]} DPI={self.target.dpi}；消息时间自演奏线程开始，采集时间相对本条 MOVE']
        if self.actions: lines.append('实际收件动作 | '+'；'.join(self.actions))
        if self.down: lines.append(self.down)
        if self.first_report: lines.extend(self.first_report[1:])
        if self.last_report and self.last_report[0]!=1: lines.extend(self.last_report[1:])
        if self.last_up: lines.append(self.last_up)
        return lines
