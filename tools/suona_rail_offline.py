"""Offline evidence reader for the 2026-12-25 recording; NOT a game/input adapter.

Developer dependencies: NumPy, ffmpeg, ffprobe. Reads a local video, prints only
measurements. The player does not import this module. Geometry is clip-specific.
"""
import argparse
import json
from pathlib import Path
import subprocess

import numpy as np

from suona_rail import W, H, LABELS, groups, detect


def controls(frame,result):
    # Actual rail-free regions from this recording, not independent panel-closed videos.
    yield 'scene',np.repeat(np.repeat(frame[80:260,80:400],2,0),2,1)
    yield 'upper_left_hud',np.repeat(np.repeat(frame[:180,:320],2,0),2,1)
    yield 'right_hud',np.repeat(np.repeat(frame[32:122,478:638],4,0),4,1)
    if result:
        x,rows,_=result
        changed=frame.copy(); y=rows[3]; changed[y-3:y+4,x+8:x+27]=frame[y+5,x+8:x+27]
        yield 'synthetic_missing_short_tick',changed
        duplicate=frame.copy(); duplicate[:,x-87:x-28]=frame[:,x-9:x+50]
        yield 'synthetic_ambiguous_rails',duplicate


def knob_location(rows,y):
    """Describe a visual position; do not quantize an intermediate/outside position to a note."""
    if y is None: return None
    ix=int(np.argmin(np.abs(np.asarray(rows)-y)))
    tag=lambda i: f'{i+1}:{LABELS[i]}'  # index from top : printed digit, read from original
    if abs(y-rows[ix])<=1.5: return 'near '+tag(ix)
    hi=int(np.searchsorted(rows,y))
    if hi==0: return 'above '+tag(0)
    if hi==len(rows): return 'below '+tag(len(rows)-1)
    return 'between '+tag(hi-1)+' and '+tag(hi)


def sound(wav,t,sr=16000):
    """128 ms Hann spectrum; harmonic spacing estimate, not MIDI or a key event."""
    i=round(t*sr); y=wav[i-1024:i+1024]
    if len(y)!=2048: return None
    db=float(10*np.log10(np.mean(y*y)+1e-12))
    spectrum=abs(np.fft.rfft(y*np.hanning(2048),8192))
    f=np.arange(220,1151); multiples=np.arange(2,6)[:,None]*f
    # Require energy on consecutive harmonics rather than assuming the loudest is f0.
    bins=np.rint(multiples*8192/sr).astype(int)
    comb=np.mean(np.log(spectrum[bins]+1e-8),axis=0)
    return {'rms_dbfs':round(db,1),'spacing_hz':int(f[comb.argmax()]) if db>-35 else None,
            'dominant_hz':round(spectrum[52:2049].argmax()*sr/8192+52*sr/8192) if db>-35 else None}


def review(path,ffmpeg,ffprobe,negatives):
    source=str(Path(path).resolve(strict=True))  # explicit local file only
    meta=json.loads(subprocess.check_output([ffprobe,'-v','error','-select_streams','v:0','-show_frames',
        '-show_entries','frame=best_effort_timestamp_time','-of','json',source]))
    times=[float(f['best_effort_timestamp_time']) for f in meta['frames']]
    base=[ffmpeg,'-v','error','-nostdin','-i',source]
    audio=subprocess.check_output(base+['-map','0:a:0','-ac','1','-ar','16000','-f','s16le','pipe:1'])
    wav=np.frombuffer(audio,dtype='<i2').astype(float)/32768
    levels=10*np.log10(np.mean(wav[:len(wav)//320*320].reshape(-1,320)**2,axis=1)+1e-12)
    loud=[(round(s*.02,3),round(e*.02,3)) for s,e in groups(levels>-35) if e-s>=5]
    records=[]; rejected={}; passed={}
    with subprocess.Popen(base+['-map','0:v:0','-an','-vf','scale=640:360,format=gray','-vsync','0','-f','rawvideo','pipe:1'],stdout=subprocess.PIPE) as proc:
        for t in times:
            buf=proc.stdout.read(W*H)
            if len(buf)!=W*H: raise ValueError('incomplete frame')
            frame=np.frombuffer(buf,np.uint8).reshape(H,W); result=detect(frame); records.append(result)
            if negatives:
                for name,control in controls(frame,result):
                    dest=rejected if detect(control) is None else passed
                    dest[name]=dest.get(name,0)+1
        if proc.stdout.read(1) or proc.wait(): raise ValueError('decoder/frame timestamp mismatch')
    samples=[]
    for requested in [0,.7,1.2,1.5,1.7,2.1,4,4.7,6.5,7.7,8.9,10.5,12.1,13.9,14.1,14.5,15.7]:
        idx=min(range(len(times)),key=lambda i:abs(times[i]-requested)); x,rows,y=records[idx] or (None,None,None)
        samples.append({'time':times[idx],'knob_y':y,'knob_y_over_height':round(y/H,4) if y is not None else None,
                        'visual_position':knob_location(rows,y),'audio':sound(wav,times[idx])})
    hits=[r for r in records if r]; knobs=[r[2] for r in hits if r[2] is not None]
    return {'decoded_frames':len(times),'detected_rails':len(hits),'detected_knobs':len(knobs),
            'x_range':[min(r[0] for r in hits),max(r[0] for r in hits)] if hits else [],
            'tick_ranges':[[min(r[1][i] for r in hits),max(r[1][i] for r in hits)] for i in range(15)] if hits else [],
            'knob_range':[min(knobs),max(knobs)] if knobs else [],'loud_intervals_s':loud,
            'negative_rejected':rejected,'negative_false_hits':passed,'samples':samples}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('file');p.add_argument('--ffmpeg',default='ffmpeg');p.add_argument('--ffprobe',default='ffprobe');p.add_argument('--controls',action='store_true')
    args=p.parse_args();print(json.dumps(review(args.file,args.ffmpeg,args.ffprobe,args.controls),indent=2))
