from atomicfile import write_text_atomic
"""Local caption appearance presets. No fonts or user data are uploaded."""
import json
import math
import re
import threading

COLORS=('caption_color','caption_active','caption_outline','caption_shadow_color','caption_box_color')
NUMBERS={'caption_size':(24,140),'caption_max_words':(1,12),'caption_shadow_depth':(0,20),
         'caption_box_opacity':(0,100),'caption_margin':(0,40)}
CHOICES={'caption_position':('top','middle','bottom'),'caption_casing':('as-is','upper','lower','title')}
KEYS=('caption_font',*COLORS,*NUMBERS,*CHOICES)
FONTS=('Arial','Arial Black','Impact','Verdana','Georgia','Nirmala UI','DejaVu Sans','Liberation Sans')

def appearance(body):
    result={}
    for key in KEYS:
        value=body.get(key)
        if value in (None,''):continue
        if key=='caption_font':
            if not isinstance(value,str) or not re.fullmatch(r'[\w -]{1,80}',value):raise ValueError('Use a font family name with letters, numbers, spaces or hyphens.')
        elif key in COLORS:
            if not isinstance(value,str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',value):raise ValueError('Choose a six-digit caption colour.')
            value=value.upper()
        elif key in CHOICES:
            if value not in CHOICES[key]:raise ValueError(f'Choose a valid {key.replace("_"," ")}.')
        else:
            lo,hi=NUMBERS[key]
            if isinstance(value,bool):raise ValueError(f'{key.replace("_"," ").capitalize()} must be an integer from {lo} to {hi}.')
            value=float(value)
            if not math.isfinite(value) or not lo<=value<=hi or value!=int(value):raise ValueError(f'{key.replace("_"," ").capitalize()} must be an integer from {lo} to {hi}.')
            value=int(value)
        result[key]=value
    return result

def ass_color(value,alpha=0):
    value=value.lstrip('#')
    return f'&H{alpha:02X}'+value[4:6]+value[2:4]+value[:2]+'&'

def attach(app,data):
    from fastapi import HTTPException
    path=data/'preferences'/'caption-brands.json';lock=threading.Lock()
    def read():
        if not path.exists():return {}
        return json.loads(path.read_text(encoding='utf-8'))
    @app.get('/brands')
    def list_brands():
        with lock:return {'profiles':read(),'fonts':list(FONTS)}
    @app.post('/brands')
    def save_brand(body:dict):
        try:
            name=str(body.get('name','')).strip()
            if not 1<=len(name)<=60:raise ValueError('Use a profile name of 1–60 characters.')
            config=appearance(body.get('settings',{}))
            if not config:raise ValueError('Choose at least one custom caption setting.')
            with lock:
                profiles=read()
                if name not in profiles and len(profiles)>=50:raise ValueError('At most 50 profiles can be saved.')
                profiles[name]=config;path.parent.mkdir(parents=True,exist_ok=True)
                write_text_atomic(path,json.dumps(profiles,ensure_ascii=False,indent=2))
            return {'name':name,'settings':config}
        except (ValueError,TypeError,OverflowError,AttributeError) as error:raise HTTPException(400,str(error))
