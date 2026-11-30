import hashlib

import pytest

import captions
from brands import appearance, attach
from fastapi import FastAPI
from fastapi.testclient import TestClient


WORDS = [dict(text='Hello', start=.1, end=.5), dict(text='world!', start=.55, end=.95)]


@pytest.mark.parametrize(('style', 'expected'), [
    ('gta', 'c317a357093bbaac0f1a640c1747823f94fb57fa8fa10377489f9a764dc99536'),
    ('bold', '50acb5111037f55fdc14638dab13961dd30df6b4e5379fa8de000fac69d552d9'),
    ('hormozi', 'bf1da7f37f4a7ab8417578dedf02ad683784eac999d61e67bbea14bba02cc23a'),
    ('mrbeast', '513a2623094b9f1e21ef65040792ad5b1cc2d0f3fe9959d7ea857a3a0e17b4e7'),
    ('clean', 'ccbe6608bffceb8cf5cf375c1160f4a17340017a078a18578fb5fbdbe4987555'),
])
def test_default_caption_bytes(tmp_path, style, expected):
    ass, srt = captions.write(WORDS, style, tmp_path, 'sample')
    rendered = ''.join((tmp_path / name).read_text(encoding='utf-8') for name in (ass, srt))
    assert hashlib.sha256(rendered.encode()).hexdigest() == expected


@pytest.mark.parametrize(('anchor', 'tag'), [
    ('top', r'\an8\pos(360,128)'), ('middle', r'\pos(360,768)'), ('bottom', r'\an2\pos(360,1152)'),
])
def test_caption_appearance_in_ass(tmp_path, anchor, tag):
    ass, srt = captions.write(WORDS, 'gta', tmp_path, 'sample', width=720, height=1280, anim='full_line',
                              appearance={'caption_position': anchor, 'caption_margin': 10,
                                          'caption_casing': 'title', 'caption_box_color': '#123456',
                                          'caption_box_opacity': 50, 'caption_shadow_color': '#ABCDEF',
                                          'caption_shadow_depth': 9})
    text = (tmp_path / ass).read_text(encoding='utf-8')
    assert 'Style: Backing,Arial,72,&HFF000000&,&HFF000000&,&H80563412&' in text
    assert text.count(tag) == 2
    assert r'\4c&H00EFCDAB&\4a&H00&\shad6' in text
    assert text.count('Hello World!') == 2
    assert 'Hello world!' in (tmp_path / srt).read_text(encoding='utf-8')


@pytest.mark.parametrize(('key', 'value'), [
    ('caption_position', 'left'), ('caption_casing', 'sentence'), ('caption_box_opacity', 101),
    ('caption_shadow_depth', -1), ('caption_margin', 3.5), ('caption_shadow_color', 'red'),
])
def test_invalid_appearance(key, value):
    with pytest.raises(ValueError):
        appearance({key: value})


def test_profiles_round_trip_explicit_zero(tmp_path):
    app = FastAPI()
    attach(app, tmp_path)
    client = TestClient(app)
    settings = dict(caption_box_color='#FFFFFF', caption_box_opacity=0, caption_shadow_depth=0,
                    caption_position='bottom', caption_margin=0, caption_casing='as-is')
    assert client.post('/brands', json={'name': 'No box', 'settings': settings}).status_code == 200
    assert client.get('/brands').json()['profiles']['No box'] == settings
