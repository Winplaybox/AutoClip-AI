import json

import pytest

import platform_packages as copy


def words(*texts):
    return [{'text': text} for text in texts]


def model_response():
    return {
        'youtube': {'title': 'A grounded title', 'hook': 'Watch the turn', 'summary': 'A sharp corner.',
                    'tags': ['racing', 'sharp corner'], 'hashtags': ['#Racing']},
        'instagram': {'hook': 'Spot the turn', 'body': 'Taking the corner.', 'cta': 'How would you turn?',
                      'hashtags': [f'#Race{i}' for i in range(15)]},
        'facebook': {'caption': 'Watch the corner.', 'hashtags': ['#Racing', '#Track', '#Corner']},
    }


def test_local_copy_uses_transcript_keywords_and_respects_limits():
    packs = copy.generate({'title': 'Fast lap ' * 45},
                          words('I took the chicane', 'really fast at the chicane', '#Racing'), use_ai=False)
    assert len(packs['youtube']['title']) <= 100
    assert 'chicane' in packs['youtube']['tags']
    assert len(', '.join(packs['youtube']['tags'])) <= 500
    assert 'chicane' in packs['youtube']['description']
    assert 'comments' in packs['instagram']['caption']
    assert len(packs['instagram']['caption'].split('#')) - 1 == 15
    assert 3 <= len(packs['facebook']['caption'].split('#')) - 1 <= 5
    assert len(packs['facebook']['caption']) < len(packs['instagram']['caption'])


@pytest.mark.parametrize(('transcript', 'phrase'), [
    ('इस रेस में तेज मोड़ आया', 'अपनी राय'),
    ('bhai yeh race mein kya turn tha', 'Apni rai'),
])
def test_local_copy_preserves_hindi_or_hinglish(transcript, phrase):
    packs = copy.generate({}, words(transcript), use_ai=False)
    assert packs['youtube']['title'] == transcript
    assert phrase in packs['instagram']['caption']


def test_missing_transcript_still_produces_all_platforms():
    packs = copy.generate({}, [])
    assert set(packs) == {'youtube', 'instagram', 'facebook'}
    assert len(packs['instagram']['caption'].split('#')) - 1 == 15


def test_valid_model_json_and_prompt(monkeypatch):
    monkeypatch.setattr(copy.smart, '_model', lambda: 'byo')

    def generate(model, prompt, budget, temperature):
        assert model == 'byo'
        assert 'Hinglish' in prompt and 'do not invent facts' in prompt.lower()
        return json.dumps(model_response())

    monkeypatch.setattr(copy.smart, '_generate', generate)
    packs = copy.generate({'language': 'hinglish'}, words('bhai yeh turn kya tha'))
    assert packs['youtube']['title'] == 'A grounded title'
    assert packs['youtube']['description'] == 'Watch the turn\n\nA sharp corner.\n\n#Racing'
    assert packs['instagram']['caption'].endswith('#Race14')


@pytest.mark.parametrize(('platform', 'key', 'value'), [
    ('youtube', 'title', 'a' * 101),
    ('youtube', 'tags', ['a' * 501]),
    ('youtube', 'tags', ['a' * 250, 'b' * 249]),
    ('youtube', 'tags', ['a word ' + 'x' * 493]),
    ('instagram', 'cta', None),
    ('instagram', 'hashtags', ['#Same'] * 15),
    ('instagram', 'hashtags', [f'#Race{i}' for i in range(26)]),
    ('facebook', 'hashtags', ['#one', '#two']),
    ('facebook', 'caption', 'x' * 150),
])
def test_rejects_bad_fields_and_limits(platform, key, value):
    data = model_response()
    data[platform][key] = value
    with pytest.raises(ValueError):
        copy.validate(json.dumps(data))


def test_invalid_json_or_provider_failure_falls_back(monkeypatch):
    def unavailable(*args):
        raise TimeoutError()

    monkeypatch.setattr(copy.smart, '_model', lambda: 'llama3.2')
    transcript = words('A fast corner took everyone by surprise')
    expected = copy.generate({}, transcript, use_ai=False)
    for response in (lambda *args: 'not JSON', lambda *args: '[]', unavailable):
        monkeypatch.setattr(copy.smart, '_generate', response)
        assert copy.generate({}, transcript) == expected
