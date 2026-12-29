import sys
import threading
from pathlib import Path
from unittest.mock import Mock

ROOT=Path(__file__).parent
sys.path.insert(0,str(ROOT))
from suona_score import parse, perform, resolve, pitch_zone
from suona_rail_live import PITCH_ORDER, align_rows_to_knob
from suona_window import Identity, SystemRailMouse


def test_system_mouse_press_move_release():
    ident=Identity(1,2,3,4,'game.exe','UnityWndClass')
    ep1=(ident,0x00100010); ep2=(ident,0x00200020)
    win=Mock()
    win.endpoint_screen.side_effect=lambda ep:(100,200) if ep==ep1 else (100,260)
    win.cursor.return_value=(8,9); win.foreground_is.return_value=True
    mouse=SystemRailMouse(win,ident,lambda:ep1,threading.RLock(),lambda:None)
    mouse.press(ep1,lambda:None)
    mouse.press(ep2,lambda:None)
    mouse.release()
    assert mouse.sent == [1,1,1], mouse.sent
    win.system_move.assert_called_once_with((100,200))
    win.system_drag_to.assert_called_once_with((100,260),step_px=4,interval=.005,gain=1.0)
    win.system_button.assert_any_call(True)
    win.system_button.assert_any_call(False)
    win.restore_cursor.assert_called_once_with((8,9),ident)


def test_score_timing_has_no_skipped_notes():
    score=parse('@bpm=120\n1 2 3 2 1')
    events=resolve(score,{1:(1,100),2:(1,90),3:(1,80)},lambda p:None)
    now=[0.0]; actions=[]
    class Mouse:
        held=False
        def press(self,point,guard): actions.append(('down',point)); self.held=True
        def release(self,guard=None):
            if self.held: actions.append(('up',None)); self.held=False
    perform(events,score.bpm,Mouse(),lambda:None,lambda *args:None,
            lambda seconds: now.__setitem__(0,now[0]+seconds),lambda:now[0],legato=True)
    assert [a[0] for a in actions] == ['down','down','down','down','down','up'], actions


def test_current_ui_and_route_constants():
    src=(ROOT/'suona_control_prototype.py').read_text(encoding='utf-8')
    assert '人工鼠标测试' in src and 'SendInput测试' in src and 'SendInput下移' in src
    assert 'def start_manual_test' in src and 'def start_sendinput_test' in src
    assert 'time.sleep(.04)' in src
    rail=(ROOT/'suona_window.py').read_text(encoding='utf-8')
    assert 'step_px=3' in rail and 'gain=self.gain' in rail


def test_suona_two_direction_zones():
    assert pitch_zone("1'") == 'up'
    assert pitch_zone(7) == 'up'
    assert pitch_zone(2) == 'up'
    assert pitch_zone(1) == 'boundary'
    assert pitch_zone('7,') == 'down'
    assert pitch_zone('1,') == 'down'
    assert 'natural' not in {'up','boundary','down'}


def test_suona_octave_markers_are_distinct():
    score=parse("@bpm=60\n3 3, ,3 .3 '1 1'")
    assert [n.pitch for n in score.notes] == [3, '3,', '3,', '3,', "1'", "1'"]
    assert pitch_zone(score.notes[0].pitch) == 'up'
    assert pitch_zone(score.notes[1].pitch) == 'down'
    assert pitch_zone(score.notes[3].pitch) == 'down'
    assert pitch_zone(score.notes[4].pitch) == 'up'


def test_suona_pitch_order_keeps_measured_unequal_rows():
    rows=(10,20,31,48,66,79,91,110,143,158,181,209,236,250,290)
    mapped=dict(zip(PITCH_ORDER,rows))
    assert mapped[3] == 79
    assert mapped['3,'] == 236
    assert mapped[3] != mapped['3,']
    assert any(b-a != rows[1]-rows[0] for a,b in zip(rows,rows[1:]))


def test_suona_knob_alignment_preserves_unequal_gaps():
    rows=(62,69,84,98,113,120,135,150,157,172,187,201,209,223,238)
    aligned=align_rows_to_knob(rows,61)
    assert aligned[5] == 119
    assert aligned[12] == 208
    assert [b-a for a,b in zip(aligned,aligned[1:])] == [b-a for a,b in zip(rows,rows[1:])]
    assert align_rows_to_knob(rows,300) == rows


def test_system_mouse_visual_residual_correction():
    ident=Identity(1,2,3,4,'game.exe','UnityWndClass')
    target=(ident,0x00100010); actual=(ident,0x00200020)
    win=Mock()
    win.endpoint_screen.side_effect=lambda ep:(100,482) if ep==target else (100,508)
    seen=iter([actual, target])
    mouse=SystemRailMouse(win,ident,lambda:target,threading.RLock(),lambda:None,
                          observe_knob=lambda:next(seen))
    mouse._correct_visual_residual(target,lambda:None)
    assert win.system_drag_delta.call_count >= 1


if __name__ == '__main__':
    test_system_mouse_press_move_release()
    test_score_timing_has_no_skipped_notes()
    test_current_ui_and_route_constants()
    test_suona_two_direction_zones()
    test_suona_octave_markers_are_distinct()
    test_suona_pitch_order_keeps_measured_unequal_rows()
    test_suona_knob_alignment_preserves_unequal_gaps()
    test_system_mouse_visual_residual_correction()
    print('internal regression ok')

