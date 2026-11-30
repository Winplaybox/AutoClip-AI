from pathlib import Path
from types import SimpleNamespace

import pytest

import action
import highlights
import live_session
import smart


@pytest.mark.parametrize(('value', 'expected'), [
    ('900', 900), (920.75, 920), (-2, 400), (2000, 1750),
    ('invalid', 1450), (None, 1450), (True, 1450), (float('inf'), 1450),
])
def test_caption_y_clamps_to_export_range(value, expected):
    from app import _clamp_caption_y

    assert _clamp_caption_y(value) == expected


def test_make_forwards_caption_toggle_and_height(monkeypatch, tmp_path):
    import app

    source = tmp_path / 'source.mp4'
    captured = []
    state = {'render': {'status': 'done'}}
    monkeypatch.setattr(app, 'DATA', tmp_path)
    monkeypatch.setattr(app, 'state', state)
    monkeypatch.setattr(app, 'threading', SimpleNamespace(
        Thread=lambda target, daemon: SimpleNamespace(start=target)))
    monkeypatch.setattr(app.app, 'neon', {'new_source': lambda body: ('', source), 'save': lambda *args: None})
    monkeypatch.setattr(app, 'probe', lambda _: {'duration': 20})
    monkeypatch.setattr(app, 'transcribe', lambda *args: (_ for _ in ()).throw(AssertionError('captions disabled')))
    monkeypatch.setattr(action, 'analyze', lambda *args: None)
    monkeypatch.setattr(app, 'export', lambda body: captured.append(body) or {'job': 'render'})

    app.make({'moments': [{'start': 1, 'end': 12}], 'captions': False, 'caption_y': 920,
              'caption_position': 'top', 'caption_margin': 0})

    assert len(captured) == 1
    assert (captured[0]['captions'], captured[0]['caption_y'], captured[0]['words']) == (False, 920, [])
    assert (captured[0]['caption_position'], captured[0]['caption_margin']) == ('top', 0)


def test_live_forwards_caption_toggle_and_height(monkeypatch, tmp_path):
    import app

    def session(target, data, render, before, after):
        return SimpleNamespace(id='session', state={}, rec=tmp_path / 'recording.mp4', start=lambda: None)

    def cut(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b'0' * 10001)
        return SimpleNamespace(returncode=0)

    captured = []
    monkeypatch.setattr(app, 'DATA', tmp_path)
    monkeypatch.setattr(app, 'LIVE', {})
    monkeypatch.setattr(app, 'state', {'render': {'status': 'done'}})
    monkeypatch.setattr(live_session, 'LiveSession', session)
    monkeypatch.setattr(app, 'subprocess', SimpleNamespace(run=cut))
    monkeypatch.setattr(app, '_dur', lambda _: 10)
    monkeypatch.setattr(app, 'transcribe', lambda *args: (_ for _ in ()).throw(AssertionError('captions disabled')))
    monkeypatch.setattr(highlights, '_audio', lambda _: ([], []))
    monkeypatch.setattr(smart, '_model', lambda: None)
    monkeypatch.setattr(app, 'export', lambda body: captured.append(body) or {'job': 'render'})

    sid = app.start_live(('twitch', 'sample'), {'captions': False, 'caption_y': 920,
                                              'caption_box_opacity': 0, 'caption_casing': 'as-is'})
    sess = app.LIVE[sid]
    sess.now = lambda: 10
    app.live_render(sess, 0, 10, 'test', 0)

    assert (captured[0]['captions'], captured[0]['caption_y'], captured[0]['words']) == (False, 920, [])
    assert (captured[0]['caption_box_opacity'], captured[0]['caption_casing']) == (0, 'as-is')
