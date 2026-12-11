"""Latin spellings for names written in Greek or Cyrillic letters, by fixed letter tables (no word lists, nothing to install).

  greek('Θεσσαλονίκη') -> 'Thessaloniki'          cyrillic('Улица Ленина', 'ru') -> 'Ulitsa Lenina'
  cyrillic('Хрещатик', 'uk') -> 'Khreshchatyk'     cyrillic('Кнез Михаилова', 'sr') -> 'Knez Mihailova'

Greek: ELOT 743 (the system on Greek road signs). Cyrillic, by language:
  ru Russian, kk Kazakh, ky Kyrgyz, tg Tajik: BGN/PCGN without marks, as on most English maps (Ye at a word's start, Kh, Shch)
  uk Ukrainian: the official 2010 national system (Kyiv, Kharkiv, Zaporizhzhia)
  be Belarusian: BGN/PCGN without marks (H for г, W for ў)
  bg Bulgarian: the official 2009 streamlined system (Sht for щ, A for ъ)
  sr Serbian, Montenegrin, Bosnian Serb: the official Latin alphabet (Gaj), the one used in those countries themselves
  mk Macedonian: the official national system
  mn Mongolian: the usual English spelling (Ulaanbaatar), without marks
A name is spelt only when every letter in it can be: otherwise None (a mixed or unknown name gets nothing, never half).
"""
import re
import unicodedata

GREEK = re.compile('[Ͱ-Ͽἀ-῿]')
CYRILLIC = re.compile('[Ѐ-ԯ]')

# ---------------------------------------------------------------- Greek (ELOT 743)
_G = {'α': 'a', 'β': 'v', 'γ': 'g', 'δ': 'd', 'ε': 'e', 'ζ': 'z', 'η': 'i', 'θ': 'th', 'ι': 'i', 'κ': 'k', 'λ': 'l', 'μ': 'm',
      'ν': 'n', 'ξ': 'x', 'ο': 'o', 'π': 'p', 'ρ': 'r', 'σ': 's', 'ς': 's', 'τ': 't', 'υ': 'y', 'φ': 'f', 'χ': 'ch', 'ψ': 'ps',
      'ω': 'o'}
_G_VOICELESS = set('θκξπσςτφχψ')
_G_VOWELS = set('αεηιουω')


def _greek_letters(word):
    """(base letter, upper, diaeresis) for each letter, accents dropped."""
    out = []
    for ch in word:
        d = unicodedata.normalize('NFD', ch)
        base = d[0]
        out.append((base.lower(), base.isupper(), '̈' in d))
    return out


def _greek_word(word):
    L = _greek_letters(word)
    res = []  # (latin, upper)
    i = 0
    n = len(L)
    while i < n:
        c, up, _ = L[i]
        nxt = L[i + 1] if i + 1 < n else None
        if c not in _G:
            return None
        if c in 'αεη' and nxt and nxt[0] == 'υ' and not nxt[2]:
            after = L[i + 2][0] if i + 2 < n else None
            res.append(({'α': 'a', 'ε': 'e', 'η': 'i'}[c] + ('' if after == 'φ' else 'f' if after is None or after in _G_VOICELESS else 'v'), up))
            i += 2  # before φ the f is that letter's own (Efimia, not Effimia)
            continue
        if c == 'ο' and nxt and nxt[0] == 'υ' and not nxt[2]:
            res.append(('ou', up))
            i += 2
            continue
        if c == 'γ' and nxt and nxt[0] in 'γξχ':
            res.append(('n', up))
            i += 1
            continue
        if c == 'μ' and nxt and nxt[0] == 'π':
            res.append(('b' if i == 0 or i + 2 >= n else 'mp', up))
            i += 2
            continue
        if c == 'ν' and nxt and nxt[0] == 'τ':
            res.append(('d' if i == 0 else 'nt', up))
            i += 2
            continue
        if c == 'γ' and nxt and nxt[0] == 'κ' and i == 0:
            res.append(('g', up))
            i += 2
            continue
        res.append((_G[c], up))
        i += 1
    return _cased(res)


def greek(text):
    return _spell(text, GREEK, _greek_word)


# ---------------------------------------------------------------- Cyrillic
_RU = {'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo', 'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k',
       'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts',
       'ч': 'ch', 'ш': 'sh', 'щ': 'shch', 'ъ': '', 'ы': 'y', 'ь': '', 'э': 'e', 'ю': 'yu', 'я': 'ya'}
TABLES = {
    'ru': _RU,
    'kk': {**_RU, 'ә': 'a', 'ғ': 'gh', 'қ': 'q', 'ң': 'ng', 'ө': 'o', 'ұ': 'u', 'ү': 'u', 'һ': 'h', 'і': 'i'},
    'ky': {**_RU, 'ж': 'j', 'ң': 'ng', 'ө': 'o', 'ү': 'u'},
    'tg': {**_RU, 'ғ': 'gh', 'ӣ': 'i', 'қ': 'q', 'ӯ': 'u', 'ҳ': 'h', 'ҷ': 'j'},
    'mn': {**_RU, 'ж': 'j', 'й': 'i', 'ъ': 'i', 'ь': 'i', 'ө': 'o', 'ү': 'u'},
    'uk': {'а': 'a', 'б': 'b', 'в': 'v', 'г': 'h', 'ґ': 'g', 'д': 'd', 'е': 'e', 'є': 'ie', 'ж': 'zh', 'з': 'z', 'и': 'y',
           'і': 'i', 'ї': 'i', 'й': 'i', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't',
           'у': 'u', 'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch', 'ь': '', 'ю': 'iu', 'я': 'ia',
           'ё': 'io', 'ы': 'y', 'э': 'e', 'ъ': ''},
    'be': {'а': 'a', 'б': 'b', 'в': 'v', 'г': 'h', 'ґ': 'g', 'д': 'd', 'е': 'e', 'ё': 'yo', 'ж': 'zh', 'з': 'z', 'і': 'i',
           'и': 'i', 'й': 'y', 'к': 'k', 'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u',
           'ў': 'w', 'ф': 'f', 'х': 'kh', 'ц': 'ts', 'ч': 'ch', 'ш': 'sh', 'щ': 'shch', 'ы': 'y', 'ь': '', 'ъ': '', 'э': 'e',
           'ю': 'yu', 'я': 'ya'},
    'bg': {'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'е': 'e', 'ж': 'zh', 'з': 'z', 'и': 'i', 'й': 'y', 'к': 'k',
           'л': 'l', 'м': 'm', 'н': 'n', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'ts',
           'ч': 'ch', 'ш': 'sh', 'щ': 'sht', 'ъ': 'a', 'ь': 'y', 'ю': 'yu', 'я': 'ya', 'ѝ': 'i'},
    'sr': {'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'ђ': 'đ', 'е': 'e', 'ж': 'ž', 'з': 'z', 'и': 'i', 'ј': 'j', 'к': 'k',
           'л': 'l', 'љ': 'lj', 'м': 'm', 'н': 'n', 'њ': 'nj', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'ћ': 'ć',
           'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'c', 'ч': 'č', 'џ': 'dž', 'ш': 'š'},
    'mk': {'а': 'a', 'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'ѓ': 'gj', 'е': 'e', 'ж': 'zh', 'з': 'z', 'ѕ': 'dz', 'и': 'i',
           'ј': 'j', 'к': 'k', 'л': 'l', 'љ': 'lj', 'м': 'm', 'н': 'n', 'њ': 'nj', 'о': 'o', 'п': 'p', 'р': 'r', 'с': 's',
           'т': 't', 'ќ': 'kj', 'у': 'u', 'ф': 'f', 'х': 'h', 'ц': 'c', 'ч': 'ch', 'џ': 'dzh', 'ш': 'sh'},
}
_VOWELS = set('аеёиоуыэюяіїєәөұүӯӣ')
# Letters spelt with Y (Ukrainian: no letter) at the start of a word, and in Russian-type systems also after a vowel or a
# hard or soft sign: Yelena, Podyezd (BGN); Yevpatoriia, Yizhakevych but Kyiv's "ia" inside (Ukrainian 2010).
_Y_START = {'ru': {'е': 'ye'}, 'kk': {'е': 'ye'}, 'ky': {'е': 'ye'}, 'tg': {'е': 'ye'}, 'mn': {'е': 'ye'},
            'be': {'е': 'ye'}, 'uk': {'є': 'ye', 'ї': 'yi', 'й': 'y', 'ю': 'yu', 'я': 'ya'}}
_Y_AFTER_VOWEL = {'ru', 'kk', 'ky', 'tg', 'mn', 'be'}


def _cyrillic_word(word, lang):
    table = TABLES[lang]
    low = word.lower()
    res = []
    for i, c in enumerate(low):
        up = word[i].isupper()
        prev = low[i - 1] if i else None
        if lang == 'bg' and low.endswith('ия') and i == len(low) - 1:
            res.append(('a', up))  # Bulgarian: "ия" at the end is "ia" (Sofia, not Sofiya)
            continue
        if lang == 'uk' and c == 'г' and prev == 'з':
            res.append(('gh', up))  # Ukrainian: зг is zgh (Zghurivka), so it is not read as zh
            continue
        start = _Y_START.get(lang, {})
        if c in start and (prev is None or (lang in _Y_AFTER_VOWEL and (prev in _VOWELS or prev in 'ъь'))):
            res.append((start[c], up))
            continue
        if c not in table:
            return None
        res.append((table[c], up))
    return _cased(res)


def cyrillic(text, lang='ru'):
    return _spell(text, CYRILLIC, lambda w: _cyrillic_word(w, lang if lang in TABLES else 'ru'))


# ---------------------------------------------------------------- shared
def _cased(parts):
    """Joins (latin, was upper) pieces: a capital letter's piece starts with a capital (Th, Ch, Shch); a word written all in
    capitals stays all capitals."""
    letters = [p for p in parts if p[0]]
    if len(letters) > 1 and all(up for _, up in letters):
        return ''.join(t for t, _ in parts).upper()
    return ''.join(t[:1].upper() + t[1:] if up else t for t, up in parts)


_WORD = re.compile(r'[^\W\d_][^\W\d_́̀̈̆]*|[̀-ͯ]', re.UNICODE)


def _spell(text, script, word_fn):
    if not script.search(text):
        return None
    out, last = [], 0
    for m in re.finditer(r'\w+', text):
        w = m.group(0)
        out.append(text[last:m.start()])
        last = m.end()
        if script.search(w):
            # Letters of the script with digits or Latin glued on ("М-7", "ЖК2") are spelt piece by piece.
            pieces = re.findall(r'\d+|[^\W\d_]+|_', w)
            spelt = []
            for p in pieces:
                if script.search(p):
                    s = word_fn(p)
                    if s is None:
                        return None
                    spelt.append(s)
                else:
                    spelt.append(p)
            out.append(''.join(spelt))
        else:
            out.append(w)
    out.append(text[last:])
    result = re.sub(r'\s+', ' ', ''.join(out)).strip()
    if GREEK.search(result) or CYRILLIC.search(result) or not result or result == text:
        return None
    return result
