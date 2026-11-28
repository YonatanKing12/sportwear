"""Descriptions, SEO titles and readable handles for the imported products (tags source:yupoo and
source:xingkong-sports, handles sw-football-*, sw-jerseys-*, sw-shorts-*), in he/en/ar.

Everything comes from the product's own data: its Hebrew title, its tags (team:, league:, audience:,
style:, player:, color:), the sportwear.player / complements / counterpart metafields and its size option.
Team, league and player names come from catalog/classification.json, colour and style words from
scripts/catalog/translate-titles.py. Nothing is invented: no fabric, no fit claims, no prices, no
originality claims, no stock or shipping claims. A player is named only when the title names them, the
product has a player: tag / sportwear.player value, or the team + number pair is in player_numbers.

Usage (run from the repo root):
  python3 scripts/catalog/product-seo.py build <products.json> <plan.json>
     products.json: the products export (nodes with id, handle, title, productType, descriptionHtml, seo,
     tags, options, pl/cp/cm metafields). plan.json: {handle: {...}} with he/en/ar body, seo titles, the
     new handle and the digests to register the translations with.
  python3 scripts/catalog/product-seo.py batch <plan.json> <handles.txt> <out-dir> [all|desc|seo]
     all (first pass): writes update-N.graphql (productUpdate per product: descriptionHtml, seo.title, handle
     with redirectNewHandle) and translations-N.graphql (translationsRegister en/ar for body_html and meta_title).
     desc / seo (after job 3): combined-N.graphql, productUpdate + translationsRegister per product, with only
     the description (body_html) or only the SEO title (meta_title); handles are not touched.
  The export may carry the readable handles: build maps them back to the old sw-* handle with the record's
  handle_map, and keeps the current one in current_handle.
"""
import hashlib, html, importlib.util, json, re, sys, zlib

spec = importlib.util.spec_from_file_location('tt', 'scripts/catalog/translate-titles.py')
TT = importlib.util.module_from_spec(spec); spec.loader.exec_module(TT)
C = TT.C
TEAMS, PLAYERS, LEAGUES = dict(C['teams']), dict(C['players']), C['leagues']
EXTRA_TEAMS = {  # teams of the November imports that classification.json does not list yet
    'beitar-jerusalem': ('בית״ר ירושלים', 'Beitar Jerusalem', 'بيتار القدس'),
    'maccabi-tel-aviv': ('מכבי תל אביב', 'Maccabi Tel Aviv', 'مكابي تل أبيب'),
    'maccabi-netanya': ('מכבי נתניה', 'Maccabi Netanya', 'مكابي نتانيا'),
    'hapoel-beer-sheva': ('הפועל באר שבע', "Hapoel Be'er Sheva", 'هبوعيل بئر السبع'),
    'hapoel-haifa': ('הפועל חיפה', 'Hapoel Haifa', 'هبوعيل حيفا'),
    'north-carolina-tar-heels': ('צפון קרוליינה טאר הילס', 'North Carolina Tar Heels', 'نورث كارولينا تار هيلز'),
}
EXTRA_PLAYERS = {
    'deni-avdija': ('דני אבדיה', 'Deni Avdija', 'ديني أفدييا'),
    'mikal-bridges': ('מיקאל ברידג׳ס', 'Mikal Bridges', 'ميكال بريدجز'),
    'jordan-clarkson': ('ג׳ורדן קלארקסון', 'Jordan Clarkson', 'جوردان كلاركسون'),
}
for s_, (he, en, ar) in EXTRA_TEAMS.items():
    TEAMS.setdefault(s_, {'he': he, 'en': en, 'ar': ar, 'match': [he]})
for s_, (he, en, ar) in EXTRA_PLAYERS.items():
    PLAYERS.setdefault(s_, {'he': he, 'en': en, 'ar': ar, 'match': [he]})
PN = C['player_numbers']
SKIP_HANDLES = {'sw-shorts-162704069', 'sw-jerseys-97381444', 'sw-jerseys-96896163', 'sw-jerseys-244984876',
                'sw-football-252374837', 'sw-football-250582309'}  # the home page picks these by handle

# Hebrew style phrase -> (he phrase in a sentence, en, ar, slug for the handle)
STYLE_TXT = {
    'City Edition': ('במהדורת העיר', 'City Edition', 'بإصدار المدينة', 'city-edition'),
    'Retro': ('בעיצוב רטרו', 'in a retro design', 'بتصميم ريترو', 'retro'),
    'Pinstripe': ('עם פסים דקים לאורכה', 'with pinstripes', 'بخطوط رفيعة طولية', 'pinstripe'),
    'Snakeskin': ('בדוגמת עור נחש', 'with a snakeskin pattern', 'بنقشة جلد الثعبان', 'snakeskin'),
    'Gradient': ('בצבע מדורג', 'in gradient colours', 'بألوان متدرجة', 'gradient'),
    'Special Edition': ('במהדורה מיוחדת', 'Special Edition', 'بإصدار خاص', 'special-edition'),
    'Tribute Edition': ('במהדורת הנצחה', 'Tribute Edition', 'بإصدار تذكاري', 'tribute'),
    'Championship Edition': ('במהדורת אליפות', 'Championship Edition', 'بإصدار البطولة', 'championship'),
    'Retirement Edition': ('במהדורת פרישה', 'Retirement Edition', 'بإصدار الاعتزال', 'retirement'),
    'Multicolor': ('בשילוב צבעים', 'in several colours', 'متعدد الألوان', 'multicolor'),
    'Collab Edition': ('במהדורה משותפת', 'Collab Edition', 'بإصدار مشترك', 'collab'),
    'Print': ('עם הדפס', 'with a print', 'مطبوع', 'print'),
    'Training': ('לאימון', 'for training', 'للتدريب', 'training'),
    'Maria Print': ('עם הדפס מריה', 'Maria print', 'بطبعة ماريا', 'maria-print'),
}
COLOR_SLUG = {en: en.lower().replace(' ', '-') for en, _ in TT.COLORS.values()}
ALT_COLORS = {  # feminine and plural forms used in alt texts -> title colour word
    'שחורה': 'שחור', 'שחורים': 'שחור', 'לבנה': 'לבן', 'לבנים': 'לבן', 'כחולה': 'כחול', 'כחולים': 'כחול',
    'ירוקה': 'ירוק', 'ירוקים': 'ירוק', 'אדומה': 'אדום', 'אדומים': 'אדום', 'סגולה': 'סגול', 'סגולים': 'סגול',
    'צהובה': 'צהוב', 'צהובים': 'צהוב', 'אפורה': 'אפור', 'אפורים': 'אפור', 'כתומה': 'כתום', 'ורודה': 'ורוד'}
TAG_COLORS = {'purple': 'סגול', 'white': 'לבן', 'black': 'שחור', 'blue': 'כחול', 'red': 'אדום', 'green': 'ירוק',
              'yellow': 'צהוב', 'grey': 'אפור', 'gray': 'אפור', 'orange': 'כתום', 'pink': 'ורוד'}
DETAIL_TR = {  # ' | detail' phrases of the November imports, which have no registered translations yet
    'לבן עם פסים אלכסוניים': ('white with diagonal stripes', 'أبيض بخطوط مائلة'),
    'צהוב עם פסים שחורים רחבים': ('yellow with wide black stripes', 'أصفر بخطوط سوداء عريضة'),
    'פסים צהובים ושחורים': ('yellow and black stripes', 'خطوط صفراء وسوداء'),
    'לבן עם עיטור שחור': ('white with black trim', 'أبيض بزخرفة سوداء'),
    'צהוב עם פס שחור': ('yellow with a black stripe', 'أصفر بخط أسود'),
    'כחול עם פסים עדינים': ('blue with fine stripes', 'أزرق بخطوط ناعمة'),
    'אדום עם דוגמה': ('red with a pattern', 'أحمر بنقشة'),
    'אדום עם פסים לבנים': ('red with white stripes', 'أحمر بخطوط بيضاء'),
    'אדום וכתפיים לבנות': ('red with white shoulders', 'أحمر بكتفين بيضاوين'),
    'שחור עם כיסים': ('black, with pockets', 'أسود، بجيوب'),
    'כחול רויאל מהדורת עיר': ('royal blue, City Edition', 'أزرق ملكي، إصدار المدينة'),
    'ירוק עם כיסים': ('green, with pockets', 'أخضر، بجيوب'),
    'לבן עם כיסים': ('white, with pockets', 'أبيض، بجيوب'),
    'ירוק־טורקיז כהה': ('dark teal green', 'أخضر فيروزي داكن'),
}
MANUAL_ATTRS = {  # titles whose colour words don't parse into the pattern: the phrase in each language
    'sw-jerseys-107501913': ('בצבעים שחור וזהב / שחור', 'in black and gold / black', 'بالأسود والذهبي / الأسود'),
    'sw-jerseys-106015302': ('בצבעים לבן וזהב / לבן', 'in white and gold / white', 'بالأبيض والذهبي / الأبيض'),
    'sw-shorts-102248925': ('בצבע לבן עם צדדים בכחול ובאדום', 'in white with blue and red sides', 'باللون الأبيض مع جانبين بالأزرق والأحمر'),
    'sw-shorts-103019469': ('בצבע כחול עם כיתוב WARRIORS בצד', 'in blue with WARRIORS lettering on the side', 'باللون الأزرق مع كتابة WARRIORS على الجانب'),
    'sw-shorts-103471716': ('בצבע לבן עם פסים צבעוניים', 'in white with colourful stripes', 'باللون الأبيض بخطوط ملونة'),
    'sw-football-249242458': ('בצבע ורוד עם עיטורים שחורים', 'in pink with black trim', 'باللون الوردي مع زخارف سوداء'),
}
SKIP_GEN = {  # left as they are: no team, a split number or an odd product type (see the record)
    'sw-jerseys-102486969', 'sw-jerseys-115260939', 'sw-jerseys-89381412', 'sw-football-222641859',
    'sw-football-217853848', 'sw-football-256580331'}
KIT_HE = {'בית': 'home', 'חוץ': 'away', 'שלישית': 'third', 'רביעית': 'fourth', 'רטרו': 'retro'}

team_names = sorted(((m, s) for s, t in TEAMS.items() for m in set(t.get('match', []) + [t['he']])),
                    key=lambda x: -len(x[0]))
player_names = sorted(((m, s) for s, p in PLAYERS.items() for m in set((p.get('match') or []) + [p['he']])),
                      key=lambda x: -len(x[0]))


THE = {'NBA', 'WNBA', 'NCAA', 'Premier League', 'Bundesliga', 'Austrian Bundesliga', 'Eredivisie', 'MLS',
       'Israeli Premier League', 'Saudi Pro League', 'Primeira Liga', 'EuroLeague', 'EFL Championship',
       'Scottish Premiership', 'Süper Lig', 'Argentine Primera División', 'Israeli Basketball Premier League'}


def fix(s, lang):
    if lang == 'he':  # a Hebrew prefix letter before a Latin word takes a maqaf: ב־NBA
        s = re.sub(r'(?<![\u0590-\u05ff])([בלמו])(?=[A-Za-z0-9])', r'\1־', s)
    if lang == 'en':
        s = re.sub(r'\b(in|In) the (' + '|'.join(re.escape(x) for x in (set(LEAGUES[k]['en'] for k in LEAGUES) - THE)) + r')\b', r'\1 \2', s)
        s = re.sub(r'\b(in|In|, ) (' + '|'.join(re.escape(x) for x in THE) + r')\b', r'\1 the \2', s).replace('the the ', 'the ')
    return s


def ensep(attrs):
    if not attrs:
        return ''
    return (' ' if attrs.startswith(('in ', 'with ', 'for ')) else ', ') + attrs


def pick(handle, options, salt=''):
    return options[zlib.crc32((handle + salt).encode()) % len(options)]


def tag(p, prefix):
    return [t[len(prefix):] for t in p['tags'] if t.startswith(prefix)]


def join_list(items, lang):
    if len(items) <= 1:
        return ''.join(items)
    if lang == 'he':
        return ', '.join(items[:-1]) + ' ו' + items[-1]
    if lang == 'ar':
        return '، '.join(items[:-1]) + ' و' + items[-1]
    return ', '.join(items[:-1]) + ' and ' + items[-1]


def parse(p):
    """Structured fields from the Hebrew title and the tags."""
    title = p['title']
    t = ' ' + title.replace('|', ' | ').replace('–', ' – ') + ' '
    kind = {'Basketball Jersey': 'jersey', 'Basketball Shorts': 'shorts'}.get(p['productType'], 'football')
    team = (tag(p, 'team:') or [None])[0]
    for m, s in team_names:
        if f' {m} ' in t and (team is None or s == team):
            t = t.replace(f' {m} ', ' ', 1); team = s; break
    player = None
    for m, s in player_names:
        if f' {m} ' in t:
            t = t.replace(f' {m} ', ' ', 1); player = s; break
    named_in_title = player is not None
    number = None
    m = re.search(r'(?:מספר |#)(\d+)', t)
    if m:
        number = m.group(1); t = t[:m.start()] + ' ' + t[m.end():]
    kids = 'kids' in tag(p, 'audience:') or bool(re.search(r'(?:^|\s)(?:לילדים|ילדים)(?:\s|$)', t))
    t = re.sub(r'(?:^|\s)(?:לילדים|ילדים)(?=\s|$)', ' ', t)
    for pre in ('גופיית כדורסל', 'מכנסי כדורסל', 'חולצת כדורגל', 'סט כדורגל', 'חולצת'):
        if t.strip().startswith(pre):
            t = t.replace(pre, ' ', 1); break
    kit = None; colors = []; styles = []; years = []; details = []; fallback = False

    def scan(words):
        r = dict(kit=None, colors=[], styles=[], years=[]); rest = []
        i = 0
        while i < len(words):
            w = words[i]; hit = False
            for he_p, en_p, ar_p in TT.PHRASES:
                pw = he_p.split()
                if words[i:i + len(pw)] == pw:
                    r['styles'].append(en_p); i += len(pw); hit = True; break
            if hit:
                continue
            base = w[1:] if w.startswith('ו') and w[1:] in TT.COLORS else w
            if w in KIT_HE and r['kit'] is None and kind == 'football':
                r['kit'] = KIT_HE[w]
            elif re.fullmatch(r'\d{2}/\d{2}|(19|20)\d{2}(/(19|20)?\d{2})?', w):
                r['years'].append(w)
            elif base in TT.COLORS:
                he_c = base; en_c, ar_c = TT.COLORS[base]
                if i + 1 < len(words) and words[i + 1] in TT.SHADES:
                    s_en, s_ar = TT.SHADES[words[i + 1]]
                    he_c += ' ' + words[i + 1]; en_c = f'{s_en} {en_c}'; ar_c = f'{ar_c} {s_ar}'; i += 1
                r['colors'].append((he_c, en_c, ar_c))
            elif w in ('–',):
                pass
            else:
                rest.append(w)
            i += 1
        return r, rest

    for k, seg in enumerate(t.split('|')):
        words = seg.split()
        if not words:
            continue
        r, rest = scan(words)
        if rest and k > 0:
            details.append(' '.join(words)); continue
        if rest:
            fallback = True
        kit = kit or r['kit']; colors += r['colors']; styles += r['styles']; years += r['years']
    detail = ', '.join(details)
    styles = list(dict.fromkeys(styles))  # 'רטרו הדפס | הדפס אדום ושחור' names the print twice
    if not player:
        mf = json.loads(p['pl']['value']) if p.get('pl') else []
        tags = mf or tag(p, 'player:')
        if len(tags) == 1:
            player = tags[0]
        elif team and number and PN.get(team, {}).get(number):
            player = PN[team][number]
    if player and player not in PLAYERS:
        player = None
    pn_ok = bool(player and team and number and PN.get(team, {}).get(number) == player)
    if not colors:  # colour from a color: tag, then from the photo alt texts (written from the photos)
        src = [TAG_COLORS[c] for c in tag(p, 'color:') if c in TAG_COLORS]
        if not src:
            for a in (p.get('media') or {}).get('nodes', []):
                for w in re.findall(r'[֐-׿״׳]+', a.get('alt') or ''):
                    if w in ALT_COLORS:
                        src.append(ALT_COLORS[w]); break
                if src:
                    break
        for c in src[:1]:
            en_c, ar_c = TT.COLORS[c]; colors.append((c, en_c, ar_c))
    sizes = [v['name'] for v in p['options'][0]['optionValues']] if p.get('options') else []
    if sizes == ['Default Title']:
        sizes = []
    return dict(fallback=fallback, kind=kind, team=team, player=player, named=named_in_title, pn_ok=pn_ok, number=number,
                kids=kids, kit=kit, colors=colors, styles=styles, years=years, detail=detail, sizes=sizes,
                league=(tag(p, 'league:') or [None])[0], source=(tag(p, 'source:') or [''])[0])


def detail_tr(p, f, lang, OLD):
    """The ' | detail' words in en/ar, from the registered title translations (older-products.json)."""
    if not f['detail']:
        return ''
    if f['detail'] in DETAIL_TR:
        return DETAIL_TR[f['detail']][0 if lang == 'en' else 1]
    o = OLD.get(p['handle'])
    if not o or o['he'] != p['title'] or ' | ' not in o.get(lang, ''):
        return None
    return o[lang].split(' | ', 1)[1]


def names(f, lang):
    team = TEAMS[f['team']][lang] if f['team'] in TEAMS else None
    player = PLAYERS[f['player']][lang] if f['player'] else None
    league = LEAGUES[f['league']][lang] if f['league'] in LEAGUES else None
    return team, player, league


def colour_phrase(f, lang):
    cs = [c[{'he': 0, 'en': 1, 'ar': 2}[lang]] for c in f['colors']]
    if not cs:
        return ''
    if lang == 'he':
        return ('בצבע ' if len(cs) == 1 else 'בצבעים ') + join_list(cs, 'he')
    if lang == 'en':
        return 'in ' + join_list([c.lower() for c in cs], 'en')
    cs = [' '.join('ال' + w for w in c.split()) for c in cs]
    return ('باللون ' if len(cs) == 1 else 'باللونين ' if len(cs) == 2 else 'بالألوان ') + join_list(cs, 'ar')


def style_bits(f, lang):
    k = {'he': 0, 'en': 1, 'ar': 2}[lang]
    out = []
    years = list(f['years'])
    for s in f['styles']:
        txt = STYLE_TXT.get(s, (s, s, s, ''))[k]
        if s.endswith('Edition') and years and f['kind'] != 'football':
            txt += ' ' + years.pop(0)
        out.append(txt)
    if years and f['kind'] != 'football':
        out.append({'he': f'דגם {years[0]}', 'en': f'the {years[0]} version', 'ar': f'إصدار {years[0]}'}[lang])
    return out


def title_of(gid, BYID, lang):
    q = BYID.get(gid)
    return q


def build_one(p, BYID, OLD):
    f = parse(p)
    h = p['handle']
    out = {'id': p['id'], 'old_handle': h, 'current_handle': p.get('current_handle', h), 'title': p['title'],
           'description_before': p.get('descriptionHtml'), 'seo_before': (p.get('seo') or {}).get('title'),
           'fields': {k: v for k, v in f.items()}}
    if h in SKIP_GEN or not f['team']:
        out['error'] = 'skipped: ' + ('no team' if not f['team'] else 'see SKIP_GEN'); return out
    texts = {}
    for lang in ('he', 'en', 'ar'):
        team, player, league = names(f, lang)
        col = colour_phrase(f, lang)
        sty = style_bits(f, lang)
        if f['kind'] == 'football' and 'Retro' in f['styles']:  # "חולצת הרטרו" already says it
            sty = [x for x in sty if x != STYLE_TXT['Retro'][{'he': 0, 'en': 1, 'ar': 2}[lang]]]
        det = f['detail'] if lang == 'he' else detail_tr(p, f, lang, OLD)
        if det is None:
            out['error'] = f'detail without {lang} translation: {f["detail"]}'; return out
        n = f['number']
        attrs = ' '.join(x for x in [col] + sty if x) if lang != 'en' else ', '.join(x for x in [col] + sty if x)
        if h in MANUAL_ATTRS:
            attrs = MANUAL_ATTRS[h][{'he': 0, 'en': 1, 'ar': 2}[lang]]
        elif det and not f['colors']:  # the detail is the colour: say it in the first sentence
            lead_det = det
            if lang == 'he' and det.split()[0] in TT.COLORS:
                lead_det = 'בצבע ' + det
            elif lang == 'en' and det.split()[0].strip(',').capitalize() in {v[0] for v in TT.COLORS.values()} | {'Royal', 'Dark'}:
                lead_det = 'in ' + det
            elif lang == 'ar' and det.split()[0].strip('،') in {v[1] for v in TT.COLORS.values()}:
                head, _, tail = det.partition('،')
                ws = head.split(); k = 0
                while k < len(ws) and not ws[k].startswith(('ب', 'و', 'مع')):
                    ws[k] = 'ال' + ws[k]; k += 1
                lead_det = 'باللون ' + ' '.join(ws) + ('،' + tail if tail else '')
            attrs = (attrs + ('، ' if lang == 'ar' else ', ') + lead_det) if attrs else lead_det
            det = ''
        paras, bullets = [], []
        if f['kind'] == 'jersey':
            if lang == 'he':
                who = (f' עם המספר {n}' if n else '') + (f' של {player}' if player else '')
                lead = pick(h, [
                    f'גופיית כדורסל של {team}{who}{", " + attrs if attrs else ""}.',
                    f'{team}{", מספר " + n if n else ""}{" של " + player if player else ""}: גופיית כדורסל{" " + attrs if attrs else ""}.',
                    f'גופייה של {team}{" " + attrs if attrs else ""}{who}.',
                ])
                if f['kids']:
                    lead = lead[:-1] + ', במידות לילדים.'
            elif lang == 'en':
                who = (f" with {player}'s number {n}" if player and n else f' with number {n}' if n else f' of {player}' if player else '')
                lead = pick(h, [
                    f"{team} basketball jersey{who}{', ' + attrs if attrs else ''}.",
                    f"{team}{' #' + n if n else ''}{' (' + player + ')' if player else ''}: a basketball jersey{ensep(attrs)}.",
                    f"A {team} jersey{who}{', ' + attrs if attrs else ''}.",
                ])
                if f['kids']:
                    lead = lead[:-1] + ", in kids' sizes."
            else:
                who = (f' بالرقم {n}' if n else '') + (f' الخاص بـ{player}' if player else '')
                lead = pick(h, [
                    f'قميص كرة سلة لفريق {team}{who}{"، " + attrs if attrs else ""}.',
                    f'{team}{"، رقم " + n if n else ""}{" (" + player + ")" if player else ""}: قميص كرة سلة{" " + attrs if attrs else ""}.',
                    f'قميص {team}{" " + attrs if attrs else ""}{who}.',
                ])
                if f['kids']:
                    lead = lead[:-1] + '، بمقاسات الأطفال.'
            paras.append(lead)
            ctx = []
            # the player is named in the first sentence; no second sentence about them
            if 'City Edition' in f['styles'] and f['league'] == 'nba':
                ctx.append({'he': 'מהדורת העיר היא העיצוב העונתי של הקבוצה לכבוד העיר שלה.',
                            'en': "The City Edition is the team's seasonal design in honour of its city.",
                            'ar': 'إصدار المدينة هو تصميم الفريق الموسمي تكريمًا لمدينته.'}[lang])
            elif 'Retro' in f['styles']:
                ctx.append({'he': f'עיצוב רטרו בהשראת הגופיות הקלאסיות של {team}.',
                            'en': f'A retro design inspired by classic {team} jerseys.',
                            'ar': f'تصميم ريترو مستوحى من قمصان {team} الكلاسيكية.'}[lang])
            if league and f['league'] in ('nba', 'wnba', 'ncaa', 'euroleague'):
                ctx.append({'he': pick(h, [f'{team} משחקת ב{league}.', f'הקבוצה: {team}, מ{league}.'], 'l'),
                            'en': pick(h, [f'{team} play in the {league}.', f'Team: {team}, {league}.'], 'l'),
                            'ar': pick(h, [f'يلعب {team} في {league}.', f'الفريق: {team}، {league}.'], 'l')}[lang])
            if ctx:
                paras.append(' '.join(ctx))
            if det:
                bullets.append({'he': f'פרט מזהה: {det}', 'en': f'Look: {det}', 'ar': f'التفاصيل: {det}'}[lang])
            bullets.append({'he': 'גופייה ללא שרוולים' + (', לילדים' if f['kids'] else ''),
                            'en': 'Sleeveless' + (", kids' jersey" if f['kids'] else ' jersey'),
                            'ar': 'قميص بلا أكمام' + (' للأطفال' if f['kids'] else '')}[lang])
        elif f['kind'] == 'shorts':
            if lang == 'he':
                lead = pick(h, [f'מכנסי כדורסל של {team}{" " + attrs if attrs else ""}.',
                                f'{team}: מכנסי כדורסל{" " + attrs if attrs else ""}.'])
                if f['kids']:
                    lead = lead[:-1] + ', לילדים.'
            elif lang == 'en':
                lead = pick(h, [f"{team} basketball shorts{ensep(attrs)}.",
                                f"{team}: basketball shorts{ensep(attrs)}."])
                if f['kids']:
                    lead = lead[:-1] + ', for kids.'
            else:
                lead = pick(h, [f'شورت كرة سلة لفريق {team}{" " + attrs if attrs else ""}.',
                                f'{team}: شورت كرة سلة{" " + attrs if attrs else ""}.'])
                if f['kids']:
                    lead = lead[:-1] + '، للأطفال.'
            paras.append(lead)
            ctx = []
            if f['source'] == 'xingkong-sports':
                ctx.append({'he': 'גרסת אוהד.', 'en': 'Fan version.', 'ar': 'نسخة المشجعين.'}[lang])
            if league:
                ctx.append({'he': f'{team} משחקת ב{league}.', 'en': f'{team} play in the {league}.',
                            'ar': f'يلعب {team} في {league}.'}[lang])
            if ctx:
                paras.append(' '.join(ctx))
            if det:
                bullets.append({'he': f'פרט מזהה: {det}', 'en': f'Look: {det}', 'ar': f'التفاصيل: {det}'}[lang])
        else:  # football
            kit = f['kit'] or (tag(p, 'kit:') or [None])[0]
            if 'Retro' in f['styles'] or (tag(p, 'style:') and 'retro' in tag(p, 'style:')):
                kit = 'retro'
            season = f['years'][0] if f['years'] else None
            kw = {'home': ('הבית', 'home', 'الأساسي'), 'away': ('החוץ', 'away', 'الاحتياطي'),
                  'third': ('השלישית', 'third', 'الثالث'), 'fourth': ('הרביעית', 'fourth', 'الرابع'),
                  'retro': ('הרטרו', 'retro', 'الريترو')}.get(kit)
            k = {'he': 0, 'en': 1, 'ar': 2}[lang]
            if lang == 'he':
                lead = f'חולצת {kw[0]} של {team}' if kw else f'חולצת כדורגל של {team}'
                if season:
                    lead += (f' מעונת {season}' if kit == 'retro' else f' לעונת {season}')
                if attrs:
                    lead += ', ' + attrs
                lead += ', לילדים.' if f['kids'] else '.'
            elif lang == 'en':
                lead = f'{team} {kw[1]} shirt' if kw else f'{team} football shirt'
                if season:
                    lead += (f' from the {season} season' if kit == 'retro' else f' for the {season} season')
                if attrs:
                    lead += ', ' + attrs
                lead += ', for kids.' if f['kids'] else '.'
            else:
                lead = f'قميص {team} {kw[2]}' if kw else f'قميص كرة قدم لفريق {team}'
                if season:
                    lead += (f' من موسم {season}' if kit == 'retro' else f' لموسم {season}')
                if attrs:
                    lead += '، ' + attrs
                lead += '، للأطفال.' if f['kids'] else '.'
            paras.append(lead)
            ctx = []
            if kit in ('home', 'away', 'third'):
                ctx.append({'home': {'he': 'זו החולצה שהקבוצה לובשת במשחקי הבית.', 'en': 'This is the shirt the team wears at home games.', 'ar': 'هذا هو القميص الذي يرتديه الفريق في مبارياته على أرضه.'},
                            'away': {'he': 'זו החולצה שהקבוצה לובשת במשחקי החוץ.', 'en': 'This is the shirt the team wears at away games.', 'ar': 'هذا هو القميص الذي يرتديه الفريق في مبارياته خارج أرضه.'},
                            'third': {'he': 'החולצה השלישית של הקבוצה, לצד ערכות הבית והחוץ.', 'en': "The team's third kit, alongside its home and away kits.", 'ar': 'القميص الثالث للفريق، إلى جانب القميصين الأساسي والاحتياطي.'}}[kit][lang])
            elif kit == 'retro':
                ctx.append({'he': f'עיצוב רטרו בהשראת חולצה קלאסית של {team}.', 'en': f'A retro design based on a classic {team} shirt.',
                            'ar': f'تصميم ريترو مستوحى من قميص كلاسيكي لفريق {team}.'}[lang])
            if league and f['league'] != 'national-teams':
                ctx.append({'he': f'{team} משחקת ב{league}.', 'en': f'{team} play in the {league}.', 'ar': f'يلعب {team} في {league}.'}[lang])
            if ctx:
                paras.append(' '.join(ctx))
            if det:
                bullets.append({'he': f'פרט מזהה: {det}', 'en': f'Look: {det}', 'ar': f'التفاصيل: {det}'}[lang])
            bullets.append({'he': 'חולצה עם שרוול קצר' if not f['kids'] else 'חולצה לילדים', 'en': 'Short-sleeved shirt' if not f['kids'] else "Kids' shirt",
                            'ar': 'قميص بأكمام قصيرة' if not f['kids'] else 'قميص للأطفال'}[lang]) if False else None
        # sizes
        if f['sizes']:
            s_he, s_en, s_ar = ', '.join(f['sizes']), ', '.join(f['sizes']), '، '.join(f['sizes'])
            if not f['kids'] and len(f['sizes']) > 2:  # adult sizes as a range: S עד XXL (XXL since 2026-11-28)
                a, b = f['sizes'][0], f['sizes'][-1]
                s_he, s_en, s_ar = f'{a} עד {b}', f'{a} to {b}', f'من {a} إلى {b}'
            if f['kids']:
                bullets.append({'he': f'מידות ילדים: {s_he}. הספק לא פרסם טבלת מידות לילדים',
                                'en': f"Kids' sizes: {s_en}. The supplier publishes no kids' size chart",
                                'ar': f'مقاسات الأطفال: {s_ar}. لم ينشر المورد جدول مقاسات للأطفال'}[lang])
            elif f['source'] == 'xingkong-sports':
                bullets.append({'he': f'מידות: {s_he}. טבלת המידות מופיעה בעמוד', 'en': f'Sizes: {s_en}. The size chart is on this page',
                                'ar': f'المقاسات: {s_ar}. جدول المقاسات في هذه الصفحة'}[lang])
            else:
                bullets.append({'he': f'מידות מבוגרים: {s_he}', 'en': f'Adult sizes: {s_en}', 'ar': f'مقاسات الكبار: {s_ar}'}[lang])
        # sets and counterparts
        comp = json.loads(p['cm']['value']) if p.get('cm') else []
        comp = [BYID[g] for g in comp if g in BYID]
        if comp:
            if f['kind'] == 'jersey':
                bullets.append({'he': 'יש לה מכנסיים תואמים באותו עיצוב, ויחד מקבלים בסל מחיר סט',
                                'en': 'Matching shorts in the same design are available; together they get the set price in the cart',
                                'ar': 'يتوفر شورت مطابق بالتصميم نفسه، ومعًا يحصلان على سعر الطقم في السلة'}[lang])
            elif f['kind'] == 'shorts':
                nums = []
                for q in comp[:4]:
                    qf = q['_f']
                    if qf['number']:
                        pl = names(qf, lang)[1]
                        nums.append(qf['number'] + (f' ({pl})' if pl else ''))
                nums = list(dict.fromkeys(nums))  # two jerseys with the same number and player: name it once
                lst = join_list(nums, lang)
                bullets.append({'he': (f'מתאימים בעיצוב לגופיות {team} עם המספרים {lst}' if len(nums) > 1 else f'מתאימים בעיצוב לגופיית {team} עם המספר {lst}' if nums else f'מתאימים בעיצוב לגופייה של {team}') + '. יחד מקבלים בסל את מחיר הסט',
                                'en': (f'They match the {team} jerseys numbered {lst}' if len(nums) > 1 else f'They match the {team} jersey with number {lst}' if nums else f'They match a {team} jersey') + ' in design. Together they get the set price in the cart',
                                'ar': (f'يتطابق تصميمه مع قمصان {team} بالأرقام {lst}' if len(nums) > 1 else f'يتطابق تصميمه مع قميص {team} بالرقم {lst}' if nums else f'يتطابق تصميمه مع قميص {team}') + '. معًا يحصلان على سعر الطقم في السلة'}[lang])
        if p.get('cp'):
            bullets.append({'he': 'יש גם גרסה ' + ('למבוגרים' if f['kids'] else 'לילדים'), 'en': 'Also available in ' + ("adult sizes" if f['kids'] else "a kids' version"),
                            'ar': 'متوفر أيضًا ' + ('بمقاسات الكبار' if f['kids'] else 'بنسخة للأطفال')}[lang])
        bullets = [b for b in bullets if b]
        paras = [fix(x, lang) for x in paras]; bullets = [fix(b, lang) for b in bullets if b]
        body = '\n'.join(f'<p>{html.escape(x, quote=False)}</p>' for x in paras)
        if bullets:
            body += '\n<ul>\n' + '\n'.join(f'<li>{html.escape(b, quote=False)}.</li>' for b in bullets) + '\n</ul>'
        if lang == 'he':
            body = '<div dir="rtl">\n' + body + '\n</div>'
        texts[lang] = body
    out['body'] = texts
    out['seo'] = seo_titles(p, f, OLD)
    out['handle'] = None if p['handle'] in SKIP_HANDLES else new_handle(p, f)
    return out


def seo_titles(p, f, OLD):
    """An SEO title only where it adds the player or the colour the product title lacks."""
    title_has_color = any(c[0].split()[0] in p['title'] for c in f['colors'])
    add_player = f['player'] and not f['named']
    add_color = f['colors'] and not title_has_color
    if not (add_player or add_color):
        return None
    res = {}
    for lang in ('he', 'en', 'ar'):
        team, player, _ = names(f, lang)
        col = ' '.join(c[{'he': 0, 'en': 1, 'ar': 2}[lang]] for c in f['colors'])
        PH = {en_p: (he_p, en_p, ar_p) for he_p, en_p, ar_p in TT.PHRASES}
        sty = [PH.get(s, (s, s, s))[{'he': 0, 'en': 1, 'ar': 2}[lang]] for s in f['styles']]
        n = f['number']
        noun = {'jersey': ('גופיית כדורסל', 'Basketball Jersey', 'قميص كرة سلة'), 'shorts': ('מכנסי כדורסל', 'Basketball Shorts', 'شورت كرة سلة'),
                'football': ('חולצת כדורגל', 'Football Shirt', 'قميص كرة قدم')}[f['kind']][{'he': 0, 'en': 1, 'ar': 2}[lang]]
        kids = {'he': 'לילדים', 'en': 'Kids', 'ar': 'للأطفال'}[lang] if f['kids'] else ''
        if lang == 'he':
            parts = [noun, team, kids, (player + ' ' + n) if player and n else (player or (f'מספר {n}' if n else '')), col, ' '.join(sty), ' '.join(f['years'])]
        elif lang == 'en':
            parts = [team, (player + ' #' + n) if player and n else (player or (f'#{n}' if n else '')), kids, noun, '–', col, ' '.join(sty), ' '.join(f['years'])]
        else:
            parts = [noun, team, kids, (player + ' ' + n) if player and n else (player or (f'رقم {n}' if n else '')), col, ' '.join(sty), ' '.join(f['years'])]
        s = re.sub(r'\s+', ' ', ' '.join(x for x in parts if x)).strip(' –')
        det = f['detail'] if lang == 'he' else detail_tr(p, f, lang, OLD)
        if f['detail'] and not det:
            return None  # the ' | detail' that tells look-alikes apart has no translation: keep the product title
        if det:  # page titles carry the detail as ', detail', so look-alike shirts keep apart
            s += ('، ' if lang == 'ar' else ', ') + det
        if len(s) > 60 and lang == 'he':
            s = s.replace('גופיית כדורסל', 'גופיית', 1)
        if len(s) > 60 and lang == 'en':
            s = s.replace('Basketball Jersey', 'Jersey', 1)
        if len(s) > 60 and lang == 'ar':
            s = s.replace('قميص كرة سلة', 'قميص', 1)
        res[lang] = s
    return res


def slug(s):
    s = s.lower().replace('&', 'and').replace("'", '').replace('×', 'x')
    s = re.sub(r'[^a-z0-9]+', '-', s)
    return '-'.join(w for w in s.strip('-').split('-') if w not in ('a', 'the', 'on'))


def new_handle(p, f):
    bits = [f['team']]
    if f['number']:
        bits.append(f['number'])
    if f['player']:
        bits.append(f['player'])
    if f['kind'] == 'football':
        kit = f['kit'] or (tag(p, 'kit:') or [None])[0]
        if 'Retro' in f['styles']:
            kit = 'retro'
        if kit:
            bits.append(kit)
    bits += [COLOR_SLUG.get(c[1], slug(c[1])) for c in f['colors'] if p['handle'] not in MANUAL_ATTRS]
    if p['handle'] in MANUAL_ATTRS:
        bits.append(slug(re.sub(r'\b(in|with|and)\b', ' ', MANUAL_ATTRS[p['handle']][1]).split('/')[0]))
    elif not f['colors'] and f['detail'] in DETAIL_TR:
        bits.append(slug(DETAIL_TR[f['detail']][0].replace('with ', '').replace(', ', ' ')))
    bits += [STYLE_TXT.get(s, (0, 0, 0, slug(s)))[3] for s in f['styles'] if s != 'Retro' or f['kind'] != 'football']
    if f['kind'] == 'football':
        bits.append('jersey')
        bits += [slug(y.replace('/', '-')) for y in f['years']]
    else:
        bits += [slug(y.replace('/', '-')) for y in f['years']]
        bits.append('jersey' if f['kind'] == 'jersey' else 'shorts')
    if f['kids']:
        bits.append('kids')
    out = []
    for w in '-'.join(b for b in bits if b).split('-'):  # kit 'special' + 'special-edition', 'print' twice
        if not out or w != out[-1]:
            out.append(w)
    return '-'.join(out)


RECORD = 'catalog/published/products-seo-2026-11-28.json'


def digest(v):
    return hashlib.sha256(v.encode('utf-8')).hexdigest()


def build(products_path, plan_path):
    P = json.load(open(products_path))
    # the export carries the readable handles (job 3); the plan stays keyed by the old sw-* handle
    try:
        back = {v: k for k, v in json.load(open(RECORD))['handle_map'].items()}
    except FileNotFoundError:
        back = {}
    for p in P:
        p['current_handle'] = p['handle']
        p['handle'] = back.get(p['handle'], p['handle'])
    OLD = json.load(open('catalog/translations/older-products.json'))['products']
    BYID = {p['id']: p for p in P}
    for p in P:
        p['_f'] = parse(p)
    plan = {}
    for p in P:
        plan[p['handle']] = build_one(p, BYID, OLD)
    # unique handles: add the album number to look-alikes (same team, number, colours and styles)
    seen = {}
    for h, x in plan.items():
        if x.get('handle'):
            seen.setdefault(x['handle'], []).append(h)
    for nh, hs in seen.items():
        if len(hs) > 1:
            for h in hs:
                o = plan[h]
                det = o['fields']['detail']
                extra = ''
                if det:
                    en = OLD.get(h, {}).get('en', '')
                    extra = slug(en.split(' | ', 1)[1]) if ' | ' in en else ''
                o['handle'] = (nh + '-' + extra) if extra else nh
    seen = {}
    for h, x in plan.items():
        if x.get('handle'):
            seen.setdefault(x['handle'], []).append(h)
    for nh, hs in seen.items():
        if len(hs) > 1:
            for h in hs:
                plan[h]['handle'] = nh + '-' + h.rsplit('-', 1)[1]
    try:
        written = {h: v['after'] for h, v in json.load(open(RECORD))['seo_titles']['done'].items()}
    except FileNotFoundError:
        written = {}
    seo_count = {}
    for x in plan.values():
        if x.get('seo'):
            seo_count[x['seo']['he']] = seo_count.get(x['seo']['he'], 0) + 1
    for h, x in plan.items():
        if x.get('handle') and len(x['handle']) > 80:
            x['handle'] = re.sub(r'(-(and|with|in|of|on))+$', '', x['handle'][:80].rsplit('-', 1)[0])  # no dangling 'and'
        if 'body' in x:
            x['digest'] = {'body_html': digest(x['body']['he'])}
            if x.get('seo') and seo_count[x['seo']['he']] > 1:
                x['seo'] = None  # two look-alikes would share one SEO title: keep their unique product titles
                if h in written:  # already live: it keeps its title, and the look-alike stays without one
                    x['seo'] = written[h]
            if x.get('seo'):
                x['digest']['meta_title'] = digest(x['seo']['he'])
        x.pop('fields', None) if False else None
    json.dump(plan, open(plan_path, 'w'), ensure_ascii=False, indent=1)
    errs = [(h, x['error']) for h, x in plan.items() if x.get('error')]
    print(len(plan), 'products,', len(errs), 'errors')
    for e in errs[:40]:
        print(' ', *e)


def q(s):
    return json.dumps(s, ensure_ascii=False)


def batch(plan_path, handles_path, out_dir, mode='all'):
    """mode 'all': description, SEO title and handle (job 1 first pass). Since the handles are done (job 3):
    'desc' writes descriptionHtml + en/ar body_html only; 'seo' writes seo.title + en/ar meta_title only.
    In 'desc' and 'seo' each product's productUpdate and translationsRegister share one document
    (aliases run in order), so the digests always match the Hebrew value just written."""
    plan = json.load(open(plan_path))
    hs = [l.strip() for l in open(handles_path) if l.strip()]
    up, tr = [], []
    for i, h in enumerate(hs):
        x = plan[h]
        gid = f'gid://shopify/Product/{x["id"].rsplit("/", 1)[1]}'
        if mode == 'all':
            inp = f'id:"{gid}",descriptionHtml:{q(x["body"]["he"])}'
            if x.get('seo'):
                inp += f',seo:{{title:{q(x["seo"]["he"])}}}'
            if x.get('handle'):
                inp += f',handle:"{x["handle"]}",redirectNewHandle:true'
        elif mode == 'desc':
            inp = f'id:"{gid}",descriptionHtml:{q(x["body"]["he"])}'
        else:
            inp = f'id:"{gid}",seo:{{title:{q(x["seo"]["he"])}}}'
        u = f'u{i}:productUpdate(product:{{{inp}}}){{userErrors{{field message}}}}'
        t = []
        for lang in ('en', 'ar'):
            if mode in ('all', 'desc'):
                t.append(f'{{locale:"{lang}",key:"body_html",value:{q(x["body"][lang])},translatableContentDigest:"{x["digest"]["body_html"]}"}}')
            if x.get('seo') and mode in ('all', 'seo'):
                t.append(f'{{locale:"{lang}",key:"meta_title",value:{q(x["seo"][lang])},translatableContentDigest:"{x["digest"]["meta_title"]}"}}')
        r = f't{i}:translationsRegister(resourceId:"{gid}",translations:[{",".join(t)}]){{userErrors{{field message}}}}'
        if mode == 'all':
            up.append(u); tr.append(r)
        else:
            up.append(u + r)
    for name, parts in ((('update', up), ('translations', tr)) if mode == 'all' else (('combined', up),)):
        docs, cur = [], []
        for x in parts:
            if cur and len('mutation{' + ''.join(cur + [x]) + '}') > 15800:
                docs.append(cur); cur = []
            cur.append(x)
        if cur:
            docs.append(cur)
        for k, d in enumerate(docs):
            open(f'{out_dir}/{name}-{k}.graphql', 'w').write('mutation{' + ''.join(d) + '}')
        print(name, len(docs), 'documents', [len('mutation{' + ''.join(d) + '}') for d in docs])


if __name__ == '__main__':
    {'build': build, 'batch': batch}[sys.argv[1]](*sys.argv[2:])
