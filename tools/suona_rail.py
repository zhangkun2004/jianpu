"""Shared geometric detector measured on the 2026-12-25 recording; no input or capture."""
from itertools import combinations
import numpy as np

W,H = 640,360
# Canonical client pixels, half-open. Contains the complete detector search (not
# just the expected x of one rail), tick probes and diagnostic ring profile.
SEARCH_RECT = (312, 16, 592, 292)
# Relative spacings observed between consecutive long '1' ticks (NOT an input map).
OFFSETS = (0,1,3,5,7,8,10,12)
LABELS = (1,7,6,5,4,3,2,1,7,6,5,4,3,2,1)


def groups(mask):
    edges=np.flatnonzero(np.diff(np.r_[False, mask, False].astype('int8')))
    return zip(edges[::2],edges[1::2])


def ridges(image,x,start,stop):
    line=image[:,x+start:x+stop].mean(axis=1)
    return line-(np.roll(line,2)+np.roll(line,-2))/2


def detect(gray):
    """Return measured x, 15 horizontal ridge rows and optional knob row, or None.

    At the canonical review scale only. No fallback to expected positions: every
    tick needs measured contrast, both periods must agree, and the rail is unique.
    """
    if gray.shape != (H,W): raise ValueError('expected 640×360 grayscale')
    region=gray[67:234,316:555].astype('float32')
    axis=np.median(region[:,4:-4]-(region[:,:-8]+region[:,8:])/2,axis=0)
    accepted=[]
    for lo,hi in groups(axis>42):
        x=int(320+lo+np.argmax(axis[lo:hi]))
        short,long=ridges(gray,x,10,25),ridges(gray,x,30,39)
        peaks=[i for i in range(39,265) if long[i]>65 and long[i]>long[i-1] and long[i]>=long[i+1]]
        for a,b,c in combinations(peaks,3):
            if not (66 <= b-a <= 106 and abs((c-b)-(b-a))<=2): continue
            ticks=[]
            for low,high,steps in ((a,b,OFFSETS),(b,c,OFFSETS[1:])):
                for step in steps:
                    predicted=round(low+(high-low)*step/12)
                    j=predicted-2+int(short[predicted-2:predicted+3].argmax())
                    if short[j]<32 or (step not in (0,12) and long[j]>short[j]*.65): break
                    ticks.append(j)
            if len(ticks)!=15 or len(set(ticks))!=15: continue
            # Both sides of the thin axis must be bright across a knob-sized span.
            flanks=np.minimum(gray[:,x-4:x-2].mean(1),gray[:,x+3:x+5].mean(1))
            ys=[(s+e-1)/2 for s,e in groups(flanks>115) if a-12<=s and e<=c+18 and 8<=e-s<=15]
            accepted.append((x,ticks,ys[0] if len(ys)==1 else None))
    return accepted[0] if len(accepted)==1 else None
