import json

import pytest

import platform_packages as copy
from clip_topics import distinct, select


CHICANE = ('The chicane looked wide open until the rear tires lost grip. I waited a beat, turned in late '
           'and carried more speed through the final corner.')
HINGLISH = ('Bhai powerplay mein bowler ne yorker dala. Yorker se wicket mila aur batter crease par hi '
            'reh gaya. Tum is situation mein kya karte?')


def words(*texts):
    return [{'text': text} for text in texts]


def model_response():
    return {
        'youtube': {'title': 'A grounded title', 'hook': 'Watch the turn', 'summary': 'A sharp corner.',
                    'tags': ['racing', 'sharp corner', 'shorts'], 'hashtags': ['#Racing']},
        'instagram': {'hook': 'Spot the turn', 'body': 'Taking the corner.', 'cta': 'How would you turn?',
                      'hashtags': ['#ShortVideo', '#CreatorCommunity', '#Motorsport', '#TrackDriving', '#RaceAnalysis',
                                   '#Chicane', '#BrakingPoint', '#RaceStrategy', '#VehicleDynamics', '#DriverPerspective',
                                   '#TurnIn', '#RearTires', '#LapTime', '#TrackLimits', '#Cornering']},
        'facebook': {'caption': 'Watch the corner.', 'question': 'Where would you brake?',
                     'hashtags': ['#Racing', '#Track', '#Corner']},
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


@pytest.mark.parametrize(('transcript', 'title', 'hook', 'niche', 'phrase', 'niche_hashtag'), [
    (CHICANE, 'The late turn that saved the lap', 'Why wait before turning into the chicane?',
     'racing', 'final corner', '#Motorsport'),
    (HINGLISH, '', '', 'cricket', 'yorker', '#Cricket'),
])
def test_high_signal_topic_copy(transcript, title, hook, niche, phrase, niche_hashtag):
    assert select(transcript, title, hook)[0] == niche
    packs = copy.generate({'title': title, 'hook': hook}, words(transcript), use_ai=False)
    youtube = packs['youtube']
    assert phrase in youtube['tags'] and 'shorts' in youtube['tags']
    assert youtube['title'].endswith('?') and len(youtube['title']) <= 60
    ig = packs['instagram']['caption'].split('\n\n')
    fb = packs['facebook']['caption'].split('\n\n')
    assert len(ig) == 4 and len(fb) == 3
    assert 15 <= len(ig[-1].split()) <= 25 and 3 <= len(fb[-1].split()) <= 5
    assert fb[0] not in (title, youtube['title']) and fb[1].endswith('?')
    assert not fb[0].endswith('…')
    assert niche_hashtag in ig[-1].split() and niche_hashtag in fb[-1].split()
    assert ig[-1].split().index(niche_hashtag) < ig[-1].split().index('#' + phrase.title().replace(' ', ''))
    for tags in (youtube['tags'], youtube['description'].split('\n\n')[-1].split(), ig[-1].split(), fb[-1].split()):
        assert list(distinct(tags)) == tags
        assert not {tag.removeprefix('#').casefold() for tag in tags} & {
            'looked', 'wide', 'open', 'until', 'rear', 'bhai', 'mein', 'usne',
        }


@pytest.mark.parametrize(('transcript', 'phrase'), [
    ('इस रेस में तेज मोड़ आया', 'अपनी राय'),
    ('bhai yeh race mein kya turn tha', 'Apni rai'),
])
def test_local_copy_preserves_hindi_or_hinglish(transcript, phrase):
    packs = copy.generate({}, words(transcript), use_ai=False)
    assert packs['youtube']['title'].endswith('?')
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
    assert packs['instagram']['caption'].endswith('#Cornering')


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
    ('facebook', 'caption', 'A grounded title'),
    ('facebook', 'question', 'Nice work'),
    ('facebook', 'hashtags', ['#Racing', '#RacingClips', '#Track']),
    ('facebook', 'hashtags', ['#Track', '#Tracks', '#TrackClip']),
    ('facebook', 'hashtags', ['#RearTires', '#Tires', '#Race']),
    ('facebook', 'hashtags', ['#AI', '#Track', '#Race']),
    ('facebook', 'hashtags', ['#looked', '#Track', '#Race']),
    ('youtube', 'tags', ['shorts', 'wide']),
    ('youtube', 'tags', ['sharp corner', 'racing']),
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
