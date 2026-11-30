"""Small, offline topic lexicon and conservative noun-phrase extraction."""
from collections import Counter
import re
import unicodedata


STOP = set('''
    a an the i me my myself we our ours ourselves you your yours yourself he him his she her hers it its they them their
    theirs themselves this that these those here there who whom whose which what where when why how all any both each few
    less many more most much neither no none other ours own same several some such than too very not only just also again
    about above across after against along among around as at before behind below beneath beside between beyond but by
    despite down during for from in inside into near of off on onto opposite out outside over past per through to toward
    under underneath until up upon via with within without and because if nor once or since so though unless whenever
    wherever whether while yet am are be been being can could did do does doing had has have having is may might must shall
    should was were will would said says say tell told talk talked go went goes come came get got give gave take takes took
    taking make made making think thought know knew see saw seen look looked looks looking watch watched feel felt found
    find finds keep kept put puts let lets try tried trying want wanted need needed seem seemed sound sounds work worked
    happen happened use used using seem become became show showed stop stopped turn turned carry carried wait waited lose
    lost start started finish finished able actual almost already always actually away back completely directly especially
    even ever exactly finally first good great immediately last late later likely long maybe nearly never next now often
    okay perhaps pretty quickly quite rather really recently right simply slowly soon still straight suddenly then together
    truly usually well wide open fast faster high low little big new old full short sure clear better best worse bad difficult
    hard easy sharp final front rear left side beat took everyone someone thing stuff something anything everything nothing
    clip clips video moment highlights content highlight auto autoclip
    ab abhi agar aaj aap aapka aise ap apna apne aur bas bahut bhi bina dono ek ham hum hame hamara hai hain haii ho hona
    hoga hota hoti hote hua hui hue ja jaha jaan jane jao jaisa jaise jab jad jahan jo jisko jise jiska jin jinhe ka ke ki
    kahan kaise kaisa kar kara kare karenge kari karna karne karo karta karte karti kartey karke khud kiya kiye kya kyu
    kyun kyon kyunki kitna koi kon kaun kuch le lekar lene lo liya liye mere mera meri main mai mein mujhe nahi nahin na
    ne par pe per phir raha rahi rahe rakh rakha rakhna sab sabhi se sirf tak tab tera tere teri tha the thi thhe to toh
    tum tumhara tujhe tu us uska uske usko usne unka unke unko unhone vah wala wali wale vo woh wo yah ye yeh yaha yahaan
    yahan yani zyada kam sach accha achha acha sahi galat de diya dekha dekho dekhna pata bola bolo bolta chalo chal gaya
    gayi gaye sun suna bhai yaar arre arey matlab bilkul pura poora wala band khula tez tej
    अब अभी अगर आज आप आपका ऐसे अपना अपने और बस बहुत बिना भी दोनों एक हम हमें हमारा है हैं हो होना होगा होता होती होते
    हुआ हुई हुए जा जहाँ जैसा जैसे जब जहां जो जिस जिसको जिसे जिन का के की कहाँ कैसे कैसा कर करा करे करना करने करो करता
    करती करते करके खुद किया किये क्या क्यों क्यूँ क्योंकि कितना कोई कौन कुछ ले लेकर लेने लो लिया लिए मेरे मेरा मेरी मैं
    में मुझे नहीं ना ने पर पे फिर रहा रही रहे रख रखना सब सभी से सिर्फ तक तब तेरा तेरे तेरी था थे थी तो तुम तुम्हारा
    तुम्हें तू उस उसका उसके उसको उसने उनका उनके उनको उन्होंने वह वाला वाली वाले वो यह ये यहाँ यहां यानी ज्यादा कम सच
    अच्छा सही गलत दे दिया देखा देखो देखना पता बोला बोलो चलता चलो चल गया गयी गई गये गए सुन सुना भाई यार अरे मतलब बिल्कुल
    पूरा पूरी बंद खुला तेज पीछे आगे सिर्फ जिसे करना आसान कठिन पहला अंतिम नया पुराना
'''.split())

_NICHES = {
    'racing': (
        'chicane|rear tires|tire grip|final corner|racing line|late apex|corner exit|braking point|lap time|track limits|pit lane|motorsport|racing|karting|grand prix|overtake|apex|tyres|tires|grip|lap|corner',
        'Motorsport|TrackDriving|RaceAnalysis|DrivingTechnique|SpeedControl|VehicleDynamics|RaceStrategy|TrackAction|Cornering|LapBreakdown|DriverPerspective|Racing',
    ),
    'cricket': (
        'cricket|wicket|powerplay|yorker|batsman|batter|bowler|bowling|batting|six wickets|cover drive|run rate|spinner|innings|ipl|crease|क्रिकेट|विकेट|गेंदबाजी|बल्लेबाजी',
        'Cricket|MatchAnalysis|PitchReport|CricketFans|BatAndBall|Matchday|CricketCommunity|GameAnalysis|MatchMoments|SportTalk|OnThePitch|CricketDiscussion',
    ),
    'gaming': (
        'gaming|gamer|gameplay|speedrun|boss fight|game mechanics|grenade|battle royale|valorant|minecraft|fortnite|soulslike|controller|checkpoint|respawn|headshot|loadout|गेमिंग|गेमप्ले',
        'Gaming|Gameplay|GameStrategy|GameBreakdown|GamerCommunity|GamingCulture|ControllerLife|GameTalk|Playthrough|GameMoments|GameCreators|GameDiscussion',
    ),
    'tech': (
        'technology|software|javascript|python|programming|coding|code review|processor|battery life|camera sensor|machine learning|graphics card|gpu|smartphone|benchmark|ai model|device|computer|android|iphone|टेक्नोलॉजी|कोडिंग',
        'Tech|TechnologyExplained|TechTalk|DigitalTools|TechCommunity|ProductInsights|TechEducation|TechDeepDive|DigitalSkills|TechLearning|TechCreators|TechDiscussion',
    ),
    'podcast': (
        'podcast|interview|guest|host|episode|conversation|storytelling|roundtable|behind the scenes|podcasting|पॉडकास्ट|इंटरव्यू',
        'Podcast|Interview|ConversationStarter|PodcastCommunity|Storytelling|AudioCreators|DiscussionTopic|GuestPerspective|LongformConversation|CreativeConversations|Podcasting|IdeasInConversation',
    ),
    'comedy': (
        'comedy|stand up|punchline|comedian|joke|sketch comedy|funny story|satire|improv|meme|कॉमेडी|मजाक|चुटकुला',
        'Comedy|Humour|ComicTiming|ComedyCommunity|LaughTogether|ComedyCreators|FunnyMoments|ComedyCulture|HumorBreak|ComicPerspective|ComedyDiscussion|LaughBreak',
    ),
    'motivation': (
        'motivation|discipline|mindset|personal growth|daily habits|goal setting|self improvement|consistency|confidence|resilience|productivity|overcoming setbacks|प्रेरणा|आदत|अनुशासन',
        'Motivation|PersonalGrowth|Mindset|BuildingHabits|GoalSetting|PersonalDevelopment|SelfReflection|GrowthJourney|DailyInspiration|SmallSteps|BetterRoutines|LessonsLearned',
    ),
}
_BROAD = ('ShortVideo', 'ContentCreators', 'WatchAndDiscuss', 'CreatorCommunity', 'StoryMoment', 'VideoBreakdown',
          'KeyTakeaway', 'OnCamera', 'AudiencePerspective', 'VideoDiscovery', 'ConversationStarter', 'WorthSharing',
          'CreatorPerspective', 'SocialVideo', 'ViewerDiscussion', 'StoryInFocus', 'CreativeMedia', 'VideoOfTheDay')
_LOW_SIGNAL_SUFFIXES = ('edly', 'ingly', 'ated', 'ised', 'ized', 'ened', 'fully', 'less', 'able')
_WORD_BOUNDARY = re.compile(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')
_META_WORDS = {'short', 'shorts', 'clip', 'clips', 'video', 'videos', 'highlight', 'highlights'}


def tokens(text):
    return ''.join(ch if ch.isalnum() or unicodedata.category(ch).startswith('M') else ' ' for ch in text).split()


def identifier(value):
    return ''.join(tokens(value)).casefold()


def clean_tag(value):
    key = identifier(value)
    words = tokens(value.casefold())
    return sum(ch.isalpha() for ch in key) >= 3 and not all(word in STOP for word in words)


def _singular(word):
    if len(word) > 4 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 4 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        return word[:-1]
    return word


def tag_key(value):
    parts = [_singular(w.casefold()) for w in tokens(_WORD_BOUNDARY.sub(' ', value))]
    key = ''.join(parts)
    base = key.rstrip('0123456789')
    if len(base) >= 3:
        key = base
    if key.endswith('fans') or key.endswith('fan'):
        key = key.removesuffix('s').removesuffix('fan') + 'community'
    for suffix in ('highlights', 'highlight', 'videos', 'video', 'shorts', 'short', 'clips', 'clip'):
        if key.endswith(suffix) and len(key) - len(suffix) >= 3:
            return key[:-len(suffix)]
    if key == ''.join(parts):
        return ''.join(part for part in parts if part not in _META_WORDS) or key
    return key


def distinct(values):
    seen = set()
    roots, qualified = set(), set()
    for value in values:
        key = tag_key(value)
        parts = tokens(_WORD_BOUNDARY.sub(' ', value))
        head = _singular(parts[-1].casefold()) if parts else ''
        if (clean_tag(value) and key not in seen
            and not (head in (roots if len(parts) > 1 else qualified))):
            seen.add(key)
            (qualified if len(parts) > 1 else roots).add(head)
            yield value


def _forms(text):
    return [(word, _singular(word.casefold())) for word in tokens(text)]


def select(transcript, title, hook):
    spoken, supplied = _forms(transcript), [_forms(title), _forms(hook)]
    tracks = [spoken, *supplied]
    counts = []
    for track in tracks:
        forms = [norm for _, norm in track]
        counts.append(Counter(' '.join(forms[i:i+n]) for n in (1, 2, 3) for i in range(len(forms)-n+1)))
    known = {}
    scores = {}
    for niche, (vocabulary, _) in _NICHES.items():
        score = 0
        for order, phrase in enumerate(vocabulary.split('|')):
            key = ' '.join(norm for _, norm in _forms(phrase))
            frequency = counts[0][key] + .5 * sum(count[key] for count in counts[1:])
            if frequency:
                specificity = (3 if len(key.split()) > 1 else 2) + (1 if order < 5 else 0)
                weight = frequency * specificity
                score += weight
                known[key] = max(known.get(key, (0, '')), (weight, phrase))
        if score:
            scores[niche] = score
    niche = max(scores, key=scores.get) if scores else ''

    unknown = {}
    for track in tracks:
        for i, (word, norm) in enumerate(track):
            previous = track[i-1][1] if i else ''
            if not clean_tag(word) or norm in STOP or word.casefold().endswith((*_LOW_SIGNAL_SUFFIXES, 'ing', 'ed', 'ly')):
                continue
            proper = bool(i and word[0].isupper() and word.casefold() not in STOP)
            if proper or previous in {'the', 'a', 'an', 'my', 'our', 'your', 'this', 'that', 'apna', 'apni', 'mera', 'meri', 'मेरा', 'अपना'}:
                frequency = counts[0][norm] + .5 * sum(count[norm] for count in counts[1:])
                unknown[norm] = (frequency, word)
    ranked = [word for _, word in sorted(known.values(), key=lambda pair: -pair[0])]
    if not ranked:
        ranked = [word for _, word in sorted(unknown.values(), key=lambda pair: -pair[0])]
    return niche, list(distinct(ranked))[:8]


def hashtags(niche, phrases, *, platform):
    niche_tags = _NICHES[niche][1].split('|') if niche else []
    specific = [''.join(word[0].upper() + word[1:] for word in tokens(phrase)) for phrase in phrases]
    if platform == 'instagram':
        count = 15
        pool = list(distinct((*_BROAD[:3], *niche_tags, *specific, *_BROAD[3:])))
        broad = [tag for tag in pool if tag in _BROAD]
        specific = [tag for tag in pool if tag in specific and tag not in niche_tags and tag not in _BROAD]
        niche_tags = [tag for tag in pool if tag in niche_tags][:max(4, count - 3 - len(specific))]
        choices = (*broad[:count - len(niche_tags) - len(specific)], *niche_tags, *specific)
    elif platform == 'facebook':
        choices = (*specific[:2], *niche_tags, 'ShortVideo', 'CreatorCommunity', 'VideoDiscussion')
        count = 4
    else:
        choices = ('Shorts', *specific[:2], *niche_tags, 'VideoBreakdown', 'CreatorCommunity')
        count = 4
    return ['#' + value for value in list(distinct(choices))[:count]]


def niche_tags(niche):
    if not niche:
        return []
    return [_WORD_BOUNDARY.sub(' ', tag).lower() for tag in _NICHES[niche][1].split('|')[:4]]
