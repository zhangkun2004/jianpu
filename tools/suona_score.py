"""唢呐短谱：纯计划与可替换的执行后端；不依赖 Tk 或 Windows。"""
from dataclasses import dataclass, replace
import re
import time

# A pitch may carry its octave marker before or after the digit.  Both forms
# are accepted because copied numbered scores use both `,3` and `3,` for the
# lower octave, and both `'1` and `1'` for the upper octave. A leading `.` or
# `·` is also accepted as the lower-octave marker used by some plain-text
# jianpu sources. A trailing `.` remains the dotted-duration marker.
NOTE = re.compile(r"(?:(?P<prefix>[,\'.·])?)(?P<digit>[0-7])(?P<suffix>[,']?)(?P<tied>_{0,2})(?P<dot>\.?)(?P<detached>!?)")


@dataclass(frozen=True)
class Note:
    pitch: int | str  # 0 = rest; ',' low or "'" high
    beats: float
    where: str
    detached: bool = False


@dataclass(frozen=True)
class Score:
    bpm: int
    notes: tuple


# The rail has one continuous axis. The center 1 is the octave boundary.
# Every pitch above it is the up-tone direction. Every pitch below it is the
# down-tone direction. There is no separate natural-tone zone.
UP_PITCHES = ("1'", 7, 6, 5, 4, 3, 2)
REFERENCE_PITCH = 1
DOWN_PITCHES = ('7,', '6,', '5,', '4,', '3,', '2,', '1,')


def pitch_zone(pitch):
    if pitch in UP_PITCHES: return 'up'
    if pitch == REFERENCE_PITCH: return 'boundary'
    if pitch in DOWN_PITCHES: return 'down'
    raise ValueError(f'不在唢呐竖轨的15个音位内：{pitch}')


def parse(text):
    bpm, notes, seen_bpm = 120, [], False
    for row, raw in enumerate(text.splitlines(), 1):
        line = raw.split('//', 1)[0]
        if line.lstrip().startswith('@'):
            match = re.fullmatch(r'\s*@bpm=(\d{1,3})\s*', line)
            if not match or seen_bpm or notes or not 20 <= int(match[1]) <= 300:
                raise ValueError(f'第 {row} 行：仅支持谱首一次 @bpm=20..300，不支持 {line.strip()}')
            bpm, seen_bpm = int(match[1]), True
            continue
        for token in re.finditer(r'[^\s|]+', line):
            word = token[0]
            pos = 0
            while pos < len(word):
                where = f'第 {row} 行第 {token.start()+pos+1} 列'
                if word[pos] == '-' and notes:
                    notes[-1] = replace(notes[-1], beats=notes[-1].beats+1)
                    pos += 1
                    continue
                m = NOTE.match(word, pos)
                if not m or (m.end() < len(word) and word[m.end()] not in '01234567-,\''):
                    raise ValueError(f'{where}：不支持「{word[pos:]}」或没有可延长的前音')
                prefix, digit, suffix = m['prefix'] or '', m['digit'], m['suffix'] or ''
                if prefix and suffix:
                    raise ValueError(f'{where}：音高标记不能同时写在数字两侧：{word[pos:m.end()]}')
                marker = prefix or suffix
                if marker in ('.', '·'):
                    marker = ','
                if marker and (digit == '0' or (marker == "'" and digit != '1')):
                    raise ValueError(f'{where}：{word[pos:m.end()]} 超出竖轨音域（低 1 到高 1）')
                pitch = digit + marker if marker else int(digit)
                notes.append(Note(pitch, (1.5 if m['dot'] else 1)/2**len(m['tied']), where, bool(m['detached'])))
                pos = m.end()
    if not notes:
        raise ValueError('谱面没有音符或休止')
    return Score(bpm, tuple(notes))


def resolve(score, points, check_point):
    """整曲先验，绝不演奏一段之后才发现后面的点不可用。"""
    result = []
    for note in score.notes:
        point = points.get(note.pitch) if note.pitch else None
        if note.pitch:
            if point is None:
                raise ValueError(f'{note.where}：当前适配器未能识别音 {note.pitch}')
            try:
                check_point(point)
            except ValueError as exc:
                raise ValueError(f'{note.where}：音 {note.pitch}：{exc}') from exc
        result.append((note, point))
    return tuple(result)


class Stopped(Exception):
    pass


def perform(events, bpm, mouse, guard, notify, wait, clock=time.perf_counter, *, legato=False):
    """整曲共用高精度单调时钟原点；调度或输入开销不顺延后续拍点。"""
    start, beats = clock(), 0.0
    for i,(note, point) in enumerate(events):
        beats += note.beats
        end = start + beats * 60 / bpm
        try:
            guard()
            if clock() >= end:
                raise Stopped('系统延迟已错过整个音符，停止而不补发；请关闭高负载程序再试')
            if point is not None:
                def before_down():
                    guard()
                    if clock() >= end:
                        raise Stopped('窗口核验延迟已错过整个音符，停止而不补发')
                mouse.press(point, before_down)
            elif legato: mouse.release()
            duration = note.beats * 60 / bpm
            notify(note, point, duration)
            cut = end-duration*.5 if note.detached and point is not None else None
            while True:
                guard()
                now=clock()
                if cut is not None and now>=cut:
                    mouse.release(guard); cut=None
                remaining = end - now
                if remaining <= 0:
                    break
                wait(min(remaining, 0.01, cut-now if cut is not None else remaining))
        except BaseException:
            # 清理例外：即使停止/失焦，也只释放本工具成功按下的左键。
            mouse.release()
            raise
        if not legato or i+1==len(events) or events[i+1][1] is None or note.detached:
            mouse.release(guard)

