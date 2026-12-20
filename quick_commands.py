"""Natural-language quick commands by fixed rules (plan v2 Phase C "Natural-language quick commands, then voice";
decisions P19 and Q22; the dawn-cut idea from the 11 November research: rule-based commands before any model).

A short request in English, Urdu (Arabic script or Roman Urdu) or Hindi (Devanagari or Roman Hindi) becomes ONE
registered command, instantly and without a model:

    understand("remove pauses longer than 1.5 s")  ->  QuickCommand("timeline.extract_many", ...)
    understand("کلپ ہٹاؤ")                          ->  QuickCommand("clip.remove", ...)
    understand("zoom in on the clip")               ->  NotUnderstood: the number is missing

Nothing is done when the rules are unsure: no rule matches, two different things match, or a number or time is
missing. The answer then says what was not understood and offers the nearest examples. Roman Urdu and Roman Hindi
share one rule set ("roman"): they are written with the same Latin words. Numbers may be digits (Western, Eastern
Arabic, Urdu or Devanagari) or number words in any of the languages.

The owner-only commands (auto_plan.NOT_FOR_MODELS) are never reachable: every rule names its command in COMMANDS
and a test checks that list. QuickRunner carries a QuickCommand out through the command layer (source "quick", one
undo step) with the window's selection and playhead; "window.go_to" moves the playhead, "history.undo" is the
editor's undo and "ui.*" triggers a menu command (Export, Transcribe, Auto Captions open their dialogs).
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

import command_layer
from text_fold import fold_script

# ----------------------------------------------------------------------------- the commands the rules may reach
# command id -> a plain title (the owner reads it in answers). Nothing here is in auto_plan.NOT_FOR_MODELS.
COMMANDS = {
    "timeline.extract_many": "Remove pauses",
    "clip.remove": "Delete clip",
    "clip.split": "Split clip",
    "audio.clip": "Clip sound",
    "marker.add": "Add marker",
    "clip.transform": "Zoom",
    "window.go_to": "Go to a time",
    "history.undo": "Undo",
    "ui.auto_captions_transcribe_word_highlighted_captions": "Auto Captions",
    "ui.transcribe_media_offline_whisper": "Transcribe Media Offline",
    "ui.export_media_video_or_sound_only_mp3_wav": "Export Media",
}
MUTE_DB = -60.0        # Silent: the lowest clip gain (audio.clip's range).
PAUSE_SECONDS = (0.2, 10.0)   # pause_cleanup.find_pauses takes 200 ms to 10 s.
ZOOM_PERCENT = (1, 300)
LANGUAGES = {"en": "English", "ur": "Urdu", "hi": "Hindi", "roman": "Roman Urdu / Hindi"}


@dataclass(frozen=True)
class QuickCommand:
    """One understood request: the registered command, its arguments ("@selected_clip", "@playhead",
    "@next_marker_name" and "@pauses:<ms>" are filled in by QuickRunner) and a plain sentence of what will be done."""
    intent: str
    command: str
    args: dict
    sentence: str
    language: str
    text: str

    @property
    def understood(self) -> bool:
        return True


@dataclass(frozen=True)
class NotUnderstood:
    """Nothing will be done: why, in plain words, and the nearest examples to say it again."""
    text: str
    reason: str
    examples: tuple
    kind: str = "no_match"   # "no_match", "ambiguous" or "missing_number"

    @property
    def understood(self) -> bool:
        return False

    @property
    def sentence(self) -> str:
        shown = "; ".join(f'"{example}"' for example in self.examples)
        return f"{self.reason} Nothing was done. Try: {shown}." if shown else f"{self.reason} Nothing was done."


# ----------------------------------------------------------------------------- normalising the words
_NUKTA = "़"
_DEVANAGARI = {chr(0x0966 + digit): str(digit) for digit in range(10)}
_LETTERS = str.maketrans({**_DEVANAGARI, _NUKTA: None, "ँ": "ं"})  # digits; nukta off; chandrabindu -> anusvara


def _letters(text: str) -> str:
    """Every script in its one form, lower case: Urdu / Arabic variants folded, Eastern Arabic, Urdu and
    Devanagari digits as Western ones, Devanagari nukta and chandrabindu unified. Patterns go through it too."""
    return fold_script(unicodedata.normalize("NFKC", text)).translate(_LETTERS).casefold()


# Polite words and openers that carry no meaning. Bounded by spaces, not \b: a Devanagari word may end in a vowel
# sign, which is a combining mark and not a word character to the regular-expression engine.
_POLITE = [
    r"(?:can|could|would|will|cud|wud) (?:you|u)", r"i want (?:you )?to", "please", "kindly", "pls", "plz", "vidu",
    "zara", "bhai", "yaar", "yar", "ji", "براہ کرم", "ذرا", "مہربانی کر کے", "مہربانی کرکے", "پلیز", "کرم",
    "कृपया", "जरा", "मेहरबानी करके", "प्लीज", "भाई", "यार",
]
_POLITE_RE = re.compile("|".join(
    "(?<!\\S)" + fold_script(unicodedata.normalize("NFKC", part)).translate(_LETTERS) + "(?!\\S)" for part in _POLITE))


def normalize(text: str) -> str:
    """The request as the rules see it: letters folded (``_letters``), punctuation gone except the ":" of a time
    and the "." or "%" of a number, polite words removed, one space between words. Devanagari vowel signs and
    the virama are combining marks (not "word" characters to the engine) and are kept on purpose."""
    folded = _letters(text).replace("'", "").replace("’", "").replace("।", " ").replace("॥", " ")
    folded = re.sub(r"(?<=\d),(?=\d)", ".", folded)           # 1,5 -> 1.5
    folded = re.sub(r"[^\w\s:%.ऀ-ॿ]", " ", folded)
    folded = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", folded)        # a full stop, not a decimal point
    folded = re.sub(r"(?<!\d):|:(?!\d)", " ", folded)          # a colon, not a time
    folded = _POLITE_RE.sub(" ", folded)
    return " ".join(folded.split())


# ----------------------------------------------------------------------------- numbers and units
NUMBER_WORDS = {
    # English
    "half": 0.5, "a half": 0.5, "one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "hundred": 100, "one and a half": 1.5, "two and a half": 2.5, "a second and a half": 1.5,
    # Roman Urdu / Hindi
    "aadha": 0.5, "adha": 0.5, "aadhaa": 0.5, "aadhe": 0.5, "ek": 1, "aik": 1, "do": 2, "teen": 3, "tin": 3,
    "char": 4, "chaar": 4, "panch": 5, "paanch": 5, "pach": 5, "chhe": 6, "che": 6, "chay": 6, "cheh": 6, "chha": 6,
    "saat": 7, "sat": 7, "aath": 8, "ath": 8, "nau": 9, "das": 10, "dus": 10, "pandrah": 15, "pandra": 15,
    "bees": 20, "bis": 20, "tees": 30, "tis": 30, "chalis": 40, "chaalis": 40, "pachas": 50, "pachaas": 50,
    "sau": 100, "dedh": 1.5, "derh": 1.5, "dhai": 2.5, "dhaai": 2.5, "adhai": 2.5, "ek aur aadha": 1.5,
    # Urdu
    "آدھا": 0.5, "آدھے": 0.5, "آدھی": 0.5, "ایک": 1, "دو": 2, "تین": 3, "چار": 4, "پانچ": 5, "چھ": 6, "چھے": 6,
    "سات": 7, "آٹھ": 8, "نو": 9, "دس": 10, "پندرہ": 15, "بیس": 20, "تیس": 30, "چالیس": 40, "پچاس": 50, "سو": 100,
    "ڈیڑھ": 1.5, "ڈھائی": 2.5,
    # Hindi
    "आधा": 0.5, "आधे": 0.5, "आधी": 0.5, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6,
    "छः": 6, "छे": 6, "छ": 6, "सात": 7, "आठ": 8, "नौ": 9, "दस": 10, "पंद्रह": 15, "बीस": 20, "तीस": 30,
    "चालीस": 40, "पचास": 50, "सौ": 100, "डेढ़": 1.5, "डेढ": 1.5, "ढाई": 2.5,
}
_WORDS = {_letters(word): value for word, value in NUMBER_WORDS.items()}
_NUM = "(?P<num>\\d+(?:\\.\\d+)?|" + "|".join(
    re.escape(word) for word in sorted(_WORDS, key=len, reverse=True)) + ")"
_SEC = (r"(?:a )?(?:s|sec|secs|second|seconds|sekand|sekund|sek|सेकंड|सेकण्ड|सेकेंड|सेकेण्ड|सेकंड्स|सेकेंड्स|"
        r"सेकंडस|سیکنڈ|سیکنڈز|سیکنڈس|سیکنڈ کے|سکینڈ)")
_PCT = r"(?:%|percent|per cent|pc|fisad|feesad|pratishat|فیصد|فی صد|پرسنٹ|प्रतिशत|फीसदी|परसेंट|फ़ीसदी)"
# "1:30", "01:05:10"; also the spoken forms whisper writes for "one thirty": "130" and "1 30".
_TIME = r"(?P<time>(?:\d{1,2}:)?\d{1,3}:\d{2}|\d{3,4}|\d{1,2} \d{2})"


def number_of(token: str) -> float | None:
    """The value of a matched number: digits (with a decimal point) or a number word in any of the languages."""
    token = _letters(token).strip()
    try:
        return float(token)
    except ValueError:
        return _WORDS.get(token)


def time_of(token: str) -> int | None:
    """Milliseconds of "M:SS", "MM:SS" or "H:MM:SS" (also "130" or "1 30", as whisper writes a spoken "one
    thirty"); None for a time that is not one."""
    token = token.strip()
    if ":" not in token:
        digits = token.replace(" ", "")
        if not digits.isdigit() or not 3 <= len(digits) <= 4:
            return None
        token = f"{digits[:-2]}:{digits[-2:]}"
    parts = token.split(":")
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        return None
    if len(numbers) == 2:
        minutes, seconds = numbers
        hours = 0
    elif len(numbers) == 3:
        hours, minutes, seconds = numbers
    else:
        return None
    if seconds >= 60 or (len(numbers) == 3 and minutes >= 60):
        return None
    return (hours * 3600 + minutes * 60 + seconds) * 1000


def clock(ms: int) -> str:
    seconds = max(0, int(ms)) // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


# ----------------------------------------------------------------------------- the rules
# Fragments shared by several rules (each language has its own words for "the selected clip").
_EN_CLIP = (r"(?:(?:the |this |that |my )?(?:selected |chosen |current |highlighted )?(?:clip|shot|piece|segment|"
            r"part|video|cut))")
_UR_CLIP = (r"(?:(?:یہ |اس |اسی |منتخب |سلیکٹڈ |سلیکٹ کیا ہوا |سلیکٹ کیے ہوئے |چنا ہوا |موجودہ )?(?:کلپ|شاٹ|حصہ|حصے|"
            r"ٹکڑا|ٹکڑے))")
_RO_CLIP = (r"(?:(?:ye |yeh |is |isi |selected |select kiya hua |select kia hua |select kiye hue |chuna hua |"
            r"maujooda |mojuda )?(?:clip|shot|hissa|hisse|tukda|tukra|piece))")
_HI_CLIP = (r"(?:(?:यह |ये |इस |इसी |चुना हुआ |चुने हुए |सिलेक्टेड |सेलेक्टेड |चयनित |मौजूदा )?(?:क्लिप|शॉट|हिस्सा|"
            r"हिस्से|टुकड़ा|टुकड़े))")
_UR_DELETE = (r"(?:ہٹاؤ|ہٹا دو|ہٹادو|ہٹائیں|ہٹا دیں|ہٹا دیجیے|نکالو|نکال دو|نکالدو|نکالیں|نکال دیں|کاٹو|کاٹ دو|کاٹدو|"
              r"کاٹیں|کاٹ دیں|ڈیلیٹ کرو|ڈیلیٹ کردو|ڈیلیٹ کر دو|ڈیلیٹ کریں|اڑا دو|اڑادو|مٹا دو|مٹادو|ریموو کرو|ریموو "
              r"کردو|"
              r"ختم کرو|ختم کردو|صاف کرو|صاف کردو)")
_RO_DELETE = (r"(?:hatao|hata do|hatado|hatayen|hatayein|hata dein|hata den|hata dijiye|nikalo|nikal do|nikaldo|"
              r"nikalein|nikalen|nikal dein|kato|kaato|kat do|katdo|kaat do|kaatdo|katen|kaaten|kaat dein|"
              r"delete karo|delete kardo|delete kar do|delete karen|delete karein|uda do|urado|udado|ura do|"
              r"mita do|mitado|remove karo|remove kardo|khatam karo|khatam kardo|khatm karo|saaf karo|saf karo|"
              r"saaf kardo)")
_HI_DELETE = (r"(?:हटाओ|हटा दो|हटादो|हटाएं|हटाएँ|हटाइए|हटा दें|हटा दीजिए|निकालो|निकाल दो|निकालदो|निकालें|निकाल दें|"
              r"काटो|काट दो|काटदो|काटें|काट दें|डिलीट करो|डिलीट कर दो|डिलीट करदो|डिलीट करें|मिटा दो|मिटादो|मिटाओ|"
              r"रिमूव करो|रिमूव कर दो|खत्म करो|खत्म कर दो|ख़त्म करो|साफ करो|साफ़ करो|साफ कर दो)")
_UR_HERE = r"(?:یہاں|یہیں|ادھر|اس جگہ|اس پوائنٹ پر|پلے ہیڈ پر|پلےہیڈ پر|کرسر پر|یہاں پر|یہاں سے)"
_RO_HERE = (r"(?:yahan|yahin|yaha|yahaan|yahan par|yahan pe|yahan se|yahin se|idhar|idhar se|is jagah|is point par|"
            r"is point pe|playhead par|playhead pe|playhead se|cursor par|cursor pe)")
_HI_HERE = (r"(?:यहाँ|यहां|यहीं|यहाँ पर|यहां पर|यहाँ से|यहां से|यहीं से|इधर|इधर से|इस जगह|इस पॉइंट पर|प्लेहेड पर|"
r"प्लेहेड पे|"
            r"प्लेहेड से|कर्सर पर|कर्सर पे)")
_UR_SPLIT = (r"(?:کاٹو|کاٹ دو|کاٹدو|کاٹیں|کاٹ دیں|سپلٹ کرو|سپلٹ کردو|سپلٹ کر دو|اسپلٹ کرو|اسپلٹ کردو|سپلٹ کریں|"
             r"تقسیم کرو|تقسیم کردو|دو ٹکڑے کرو|دو ٹکڑے کردو|دو حصے کرو|دو حصے کردو|کٹ کرو|کٹ کردو|کٹ لگاؤ|کٹ لگا دو|"
             r"کٹ لگادو|کٹ ماردو|کٹ مارو|توڑو|توڑ دو)")
_RO_SPLIT = (r"(?:kato|kaato|kat do|katdo|kaat do|kaatdo|katen|kaaten|kaat dein|split karo|split kardo|split kar do|"
             r"split karen|split karein|taqseem karo|do tukde karo|do tukde kardo|do tukre karo|do hisse karo|"
             r"do hisse kardo|cut karo|cut kardo|cut kar do|cut lagao|cut laga do|cut lagado|cut maro|cut mardo|"
             r"todo|tod do|toro|tor do)")
_HI_SPLIT = (r"(?:काटो|काट दो|काटदो|काटें|काट दें|स्प्लिट करो|स्प्लिट कर दो|स्प्लिट करदो|स्प्लिट करें|बाँटो|बांटो|"
r"बाँट दो|"
             r"बांट दो|दो टुकड़े करो|दो टुकड़े कर दो|दो हिस्से करो|दो हिस्से कर दो|कट करो|कट कर दो|कट लगाओ|कट लगा दो|"
             r"कट लगादो|कट मारो|तोड़ो|तोड़ दो)")
_UR_PAUSE = r"(?:وقفے|وقفہ|وقفوں|خاموشی|خاموشیاں|خاموشیوں|پاز|پازز|پاؤز|سکوت|گیپ|گیپس|چپ|رکاوٹیں|سائلنس)"
_RO_PAUSE = (r"(?:pause|pauses|pauz|pauzes|pauzz|paz|waqfe|waqfa|waqfay|khamoshi|khamoshiyan|khamoshiyon|chuppi|"
             r"chup|gap|gaps|silence|silences|viram|wiram|rukawat|rukawatein|sannata|sannate)")
_HI_PAUSE = (r"(?:विराम|पॉज़|पॉज|पॉज़ेज़|पाउज़|पाउज|चुप्पी|खामोशी|ख़ामोशी|गैप|गैप्स|साइलेंस|रुकावट|रुकावटें|सन्नाटा|"
             r"सन्नाटे|ठहराव)")
_UR_LONGER = r"(?:لمبے|لمبی|لمبا|زیادہ|زائد|بڑے|بڑی|بڑا|اوپر|اوپر کے|زیادہ کے|لمبے والے|اوپر والے|زیادہ والے)"
_RO_LONGER = (r"(?:lambe|lambi|lamba|zyada|ziada|zyaada|zada|zaid|jyada|jada|jyaada|bade|bare|badi|bari|upar|"
              r"upar ke|zyada ke|jyada ke|lambe wale|upar wale|zyada wale|jyada wale|adhik|lambe waale)")
_HI_LONGER = (r"(?:लंबे|लम्बे|लंबी|लम्बी|लंबा|लम्बा|ज़्यादा|ज्यादा|जादा|ज़ादा|अधिक|बड़े|बड़ी|बड़ा|ऊपर|ऊपर के|ज्यादा "
r"के|"
              r"लंबे वाले|ऊपर वाले|ज्यादा वाले)")
_UR_SOUND = r"(?:آواز|ساؤنڈ|آڈیو|والیوم|وولیوم)"
_RO_SOUND = r"(?:awaz|awaaz|aawaz|aawaaz|sound|audio|volume|voice)"
_HI_SOUND = r"(?:आवाज़|आवाज|साउंड|ऑडियो|वॉल्यूम|वॉल्युम|वाल्यूम)"
_UR_ADD = (r"(?:لگاؤ|لگا دو|لگادو|لگائیں|لگا دیں|لگا دیجیے|ڈالو|ڈال دو|ڈالدو|ڈالیں|بناؤ|بنا دو|بنادو|بنائیں|رکھو|رکھ "
           r"دو|ایڈ کرو|ایڈ کردو|ایڈ کر دو|شامل کرو|شامل کردو)")
_RO_ADD = (r"(?:lagao|laga do|lagado|lagayen|lagaen|lagayein|laga dein|laga den|dalo|daal do|daldo|daaldo|dalen|"
           r"banao|bana do|banado|banayen|banaen|rakho|rakh do|add karo|add kardo|add kar do|shamil karo|shamil "
           r"kardo|"
           r"jodo|jod do)")
_HI_ADD = (r"(?:लगाओ|लगा दो|लगादो|लगाएं|लगाएँ|लगाइए|लगा दें|डालो|डाल दो|डालदो|डालें|बनाओ|बना दो|बनादो|बनाएं|बनाएँ|"
           r"रखो|रख दो|जोड़ो|जोड़ दो|जोड़ें|ऐड करो|ऐड कर दो|ऐड करदो|शामिल करो|शामिल कर दो)")
_EN_GO = (r"(?:go|jump|move|skip|seek|scrub|take me|move the playhead|put the playhead|set the playhead|playhead|"
          r"cursor|position)")
_EN_CAPTIONS = r"(?:captions?|subtitles?|subs|closed captions|cc)"
_UR_CAPTIONS = r"(?:کیپشن|کیپشنز|کیپشنس|سب ٹائٹل|سب ٹائٹلز|سبٹائٹل|سبٹائٹلز|سب ٹائیٹل|سب ٹائیٹلز)"
_RO_CAPTIONS = r"(?:caption|captions|captionz|subtitle|subtitles|subs|captn)"
_HI_CAPTIONS = r"(?:कैप्शन|कैप्शंस|कैप्शन्स|कैप्शनस|सबटाइटल|सबटाइटल्स|सबटाइटिल|उपशीर्षक)"
_EN_MUTE_WORDS = (r"(?:mute|silence|hush|(?:turn off|switch off|kill|cut|drop|remove) (?:the |this |its |that )?"
                  r"(?:sound|audio|volume|voice))")

# (intent, language, pattern). A pattern matches the whole normalised request (re.fullmatch); it goes through
# _letters too, so one spelling of each word is enough. Group "num" is a number, "time" a time, "name*" a marker name.
RULES = [
    # ----- remove pauses longer than N s
    ("remove_pauses", "en",
     r"(?:remove|delete|cut|cut out|take out|trim|clean|clean up|clear|drop|tighten|kill|strip)(?: all| every| any)?"
     r"(?: of)?(?: the| those| these)? (?:long |dead |empty )?(?:pauses?|silences?|gaps?|dead air|quiet parts?|"
     r"breaks?)"
     r"(?: (?:that are |which are )?(?:longer|more|greater|bigger|larger|wider) than| (?:of )?over| above| beyond|"
     r" from| of more than| of)? " + _NUM + r"(?: ?" + _SEC + r")?(?: (?:long|or more|and (?:up|more|longer)))?"
     r"(?: (?:from|in|on|of) " + _EN_CLIP + r")?"),
    ("remove_pauses", "ur",
     r"(?:" + _UR_CLIP + r"(?: سے| میں سے| کے| میں| کی| کا) )?" + _NUM + r" ?" + _SEC + r"(?: سے| سے بھی)? ?" +
     _UR_LONGER +
     r"? ?(?:کے |والے |والی )?" + _UR_PAUSE + r"(?: کو| سب| سارے)? " + _UR_DELETE + r"(?: " + _UR_CLIP +
     r"(?: سے| میں سے))?"),
    ("remove_pauses", "ur",
     _UR_PAUSE + r"(?: کو)? " + _UR_DELETE + r" جو " + _NUM + r" ?" + _SEC + r" سے (?:لمبے|زیادہ|بڑے|اوپر|زائد) "
     r"(?:ہیں|ہوں|ہو)"),
    ("remove_pauses", "roman",
     r"(?:" + _RO_CLIP + r"(?: se| mein se| me se| ke| mein| me| ki| ka) )?" + _NUM + r" ?" + _SEC +
     r"(?: se| se bhi)? ?" +
     _RO_LONGER + r"? ?(?:ke |wale |wali |waale )?" + _RO_PAUSE + r"(?: ko| sab| saare| sare)? " + _RO_DELETE +
     r"(?: " + _RO_CLIP + r"(?: se| mein se| me se))?"),
    ("remove_pauses", "roman",
     _RO_PAUSE + r"(?: ko)? " + _RO_DELETE + r" jo " + _NUM + r" ?" + _SEC + r" se (?:lambe|zyada|jyada|bade|bare|"
     r"upar|zaid|adhik) (?:hain|hon|ho|hai)"),
    ("remove_pauses", "hi",
     r"(?:" + _HI_CLIP + r"(?: से| में से| के| में| की| का) )?" + _NUM + r" ?" + _SEC + r"(?: से| से भी)? ?" +
     _HI_LONGER +
     r"? ?(?:के |वाले |वाली )?" + _HI_PAUSE + r"(?: को| सब| सारे)? " + _HI_DELETE + r"(?: " + _HI_CLIP +
     r"(?: से| में से))?"),
    ("remove_pauses", "hi",
     _HI_PAUSE + r"(?: को)? " + _HI_DELETE + r" जो " + _NUM + r" ?" + _SEC + r" से (?:लंबे|लम्बे|ज्यादा|ज़्यादा|बड़े|"
     r"ऊपर|अधिक) (?:हैं|हों|हो|है)"),
    # ----- delete the selected clip
    ("delete_clip", "en",
     r"(?:delete|remove|cut out|cut|erase|trash|drop|get rid of|take out|kill|bin|discard) " + _EN_CLIP +
     r"(?: (?:and close the gap|ripple|with ripple))?"),
    ("delete_clip", "en", r"(?:ripple delete|ripple)(?: " + _EN_CLIP + r")?"),
    ("delete_clip", "ur", _UR_CLIP + r"(?: کو)? " + _UR_DELETE),
    ("delete_clip", "roman", _RO_CLIP + r"(?: ko)? " + _RO_DELETE),
    ("delete_clip", "hi", _HI_CLIP + r"(?: को)? " + _HI_DELETE),
    # ----- split at the playhead
    ("split", "en",
     r"(?:split|cut|divide|slice|razor|chop|break)(?: " + _EN_CLIP + r")?(?: (?:here|right here|at (?:the )?playhead|"
     r"at (?:the )?cursor|at this point|at this position|in two|in half|into two|at the play head))"),
    ("split", "en", r"(?:split|divide)(?: " + _EN_CLIP + r")?(?: in two| in half| into two)?"),
    ("split", "en", r"(?:make|put|add) a cut(?: here| at (?:the )?playhead)?"),
    ("split", "ur", _UR_HERE + r"(?: سے)?(?: " + _UR_CLIP + r"(?: کو)?)? " + _UR_SPLIT),
    ("split", "ur", _UR_CLIP + r"(?: کو)? " + _UR_HERE + r"(?: سے)? " + _UR_SPLIT),
    ("split", "ur", r"(?:" + _UR_CLIP + r"(?: کو)? )?(?:سپلٹ کرو|سپلٹ کردو|اسپلٹ کرو|اسپلٹ کردو|سپلٹ کریں|دو ٹکڑے "
     r"کرو|دو حصے کرو|کٹ لگاؤ|کٹ لگا دو|کٹ لگادو|کٹ مارو|کٹ ماردو)"),
    ("split", "roman", _RO_HERE + r"(?: se)?(?: " + _RO_CLIP + r"(?: ko)?)? " + _RO_SPLIT),
    ("split", "roman", _RO_CLIP + r"(?: ko)? " + _RO_HERE + r"(?: se)? " + _RO_SPLIT),
    ("split", "roman", r"(?:" + _RO_CLIP + r"(?: ko)? )?(?:split karo|split kardo|split kar do|split karen|split "
     r"karein|do tukde karo|do tukre karo|do hisse karo|cut lagao|cut laga do|cut lagado|cut maro|cut mardo)"),
    ("split", "hi", _HI_HERE + r"(?: से)?(?: " + _HI_CLIP + r"(?: को)?)? " + _HI_SPLIT),
    ("split", "hi", _HI_CLIP + r"(?: को)? " + _HI_HERE + r"(?: से)? " + _HI_SPLIT),
    ("split", "hi", r"(?:" + _HI_CLIP + r"(?: को)? )?(?:स्प्लिट करो|स्प्लिट कर दो|स्प्लिट करदो|स्प्लिट करें|दो "
     r"टुकड़े करो|दो हिस्से करो|कट लगाओ|कट लगा दो|कट लगादो|कट मारो)"),
    # ----- mute / unmute the selected clip
    ("mute", "en",
     _EN_MUTE_WORDS + r"(?: (?:the |this |its |that )?(?:sound|audio|volume|voice) (?:of|on|from|in))?(?: " + _EN_CLIP
     +
     r"| it| this| that| the sound| the audio| the volume| the voice| sound| audio| volume)?(?: (?:off|out))?"),
    ("mute", "en", r"(?:the |this )?(?:sound|audio|volume) (?:off|out)(?: (?:on|for|of) " + _EN_CLIP + r")?"),
    ("mute", "en", r"(?:no sound|no audio|silent)(?: (?:on|for) " + _EN_CLIP + r")?"),
    ("mute", "ur",
     r"(?:" + _UR_CLIP + r"(?: کی| کا| کو| سے)? )?" + _UR_SOUND + r"(?: کو)? (?:بند کرو|بند کردو|بند کر دو|بند کریں|"
     r"بند کر دیں|"
     r"میوٹ کرو|میوٹ کردو|میوٹ کر دو|میوٹ کریں|خاموش کرو|خاموش کردو|خاموش کر دو|ہٹاؤ|ہٹا دو|ہٹادو|نکالو|نکال دو|آف "
     r"کرو|آف کردو|کاٹو|کاٹ دو)"),
    ("mute", "ur", r"(?:" + _UR_CLIP + r"(?: کو)? )?(?:میوٹ کرو|میوٹ کردو|میوٹ کر دو|میوٹ کریں|خاموش کرو|خاموش کردو|"
     r"خاموش کر دو|میوٹ|چپ کراؤ|چپ کرو)"),
    ("mute", "roman",
     r"(?:" + _RO_CLIP + r"(?: ki| ka| ko| se)? )?" + _RO_SOUND + r"(?: ko)? (?:band karo|band kardo|band kar do|"
     r"band karen|"
     r"band karein|band kar dein|bandh karo|bandh kardo|mute karo|mute kardo|mute kar do|mute karen|khamosh karo|"
     r"khamosh kardo|"
     r"chup karo|chup kardo|hatao|hata do|hatado|nikalo|nikal do|off karo|off kardo|kato|kaato|kat do)"),
    ("mute", "roman", r"(?:" + _RO_CLIP + r"(?: ko)? )?(?:mute karo|mute kardo|mute kar do|mute karen|mute karein|"
     r"khamosh karo|khamosh kardo|chup karao|chup karo|mute)"),
    ("mute", "hi",
     r"(?:" + _HI_CLIP + r"(?: की| का| को| से)? )?" + _HI_SOUND + r"(?: को)? (?:बंद करो|बंद कर दो|बंद करदो|बंद करें|"
     r"बंद कर दें|"
     r"म्यूट करो|म्यूट कर दो|म्यूट करदो|म्यूट करें|चुप करो|चुप कर दो|शांत करो|हटाओ|हटा दो|हटादो|निकालो|निकाल दो|ऑफ "
     r"करो|ऑफ कर दो|काटो|काट दो)"),
    ("mute", "hi", r"(?:" + _HI_CLIP + r"(?: को)? )?(?:म्यूट करो|म्यूट कर दो|म्यूट करदो|म्यूट करें|चुप करो|चुप कराओ|"
     r"शांत करो|म्यूट)"),
    ("unmute", "en",
     r"(?:unmute|un mute|unsilence)(?: (?:the |this |its )?(?:sound|audio|volume) (?:of|on))?(?: " + _EN_CLIP +
     r"| it| this| that| the sound| the audio| the volume)?"),
    ("unmute", "en",
     r"(?:turn|switch|put|bring) (?:on|up|back|back on) (?:the |this |its )?(?:sound|audio|volume|voice)(?: (?:of|on|"
     r"for) " + _EN_CLIP + r")?(?: back| back on| on)?"),
    ("unmute", "en",
     r"(?:turn|switch|put|bring) (?:the |this |its )?(?:sound|audio|volume|voice)(?: (?:of|on|for) " + _EN_CLIP +
     r")? (?:back on|on|up|back)"),
    ("unmute", "en", r"(?:the |this )?(?:sound|audio|volume) (?:back )?on(?: (?:on|for|of) " + _EN_CLIP + r")?"),
    ("unmute", "ur",
     r"(?:" + _UR_CLIP + r"(?: کی| کا| کو)? )?" + _UR_SOUND + r"(?: کو)? (?:چالو کرو|چالو کردو|چالو کر دو|چالو کریں|"
     r"کھولو|کھول دو|کھولدو|"
     r"آن کرو|آن کردو|آن کر دو|واپس لاؤ|واپس لے آؤ|واپس کرو|واپس کردو|واپس چلاؤ|چلاؤ|چلا دو|ان میوٹ کرو|انمیوٹ کرو)"),
    ("unmute", "ur", r"(?:" + _UR_CLIP + r"(?: کو)? )?(?:ان میوٹ کرو|انمیوٹ کرو|ان میوٹ کردو|انمیوٹ کردو|ان میوٹ|"
     r"انمیوٹ)"),
    ("unmute", "roman",
     r"(?:" + _RO_CLIP + r"(?: ki| ka| ko)? )?" + _RO_SOUND + r"(?: ko)? (?:chalu karo|chalu kardo|chalu kar do|"
     r"chalu karen|chaloo karo|"
     r"kholo|khol do|kholdo|on karo|on kardo|on kar do|wapas lao|wapis lao|wapas le aao|wapas karo|wapas kardo|wapis "
     r"karo|"
     r"wapas chalao|chalao|chala do|unmute karo|unmute kardo)"),
    ("unmute", "roman", r"(?:" + _RO_CLIP + r"(?: ko)? )?(?:unmute karo|unmute kardo|unmute kar do|unmute karen|un "
     r"mute karo|unmute)"),
    ("unmute", "hi",
     r"(?:" + _HI_CLIP + r"(?: की| का| को)? )?" + _HI_SOUND + r"(?: को)? (?:चालू करो|चालू कर दो|चालू करदो|चालू करें|"
     r"खोलो|खोल दो|खोलदो|"
     r"ऑन करो|ऑन कर दो|ऑन करदो|वापस लाओ|वापस ले आओ|वापस करो|वापस कर दो|वापस चलाओ|चलाओ|चला दो|अनम्यूट करो|अनम्यूट कर "
     r"दो)"),
    ("unmute", "hi", r"(?:" + _HI_CLIP + r"(?: को)? )?(?:अनम्यूट करो|अनम्यूट कर दो|अनम्यूट करदो|अन म्यूट करो|अनम्यूट)"),
    # ----- add a marker here (with a name)
    ("marker", "en",
     r"(?:add|put|drop|place|set|make|create|insert|leave) (?:a |an |new |a new )?marker(?: (?:here|right here|at "
     r"(?:the )?playhead|"
     r"at this point|at the cursor|at the play head))?(?: (?:called|named|name|titled|labelled|labeled|with (?:the "
     r")?name|"
     r"with (?:the )?label|as|for|saying|that says|say) (?P<name1>.+))?"),
    ("marker", "en", r"mark (?:this|here|this point|this spot|this moment)(?: as (?P<name1>.+))?"),
    ("marker", "en", r"marker(?: (?:here|at (?:the )?playhead))?(?: (?:called|named|name|titled|as) (?P<name1>.+))?"),
    ("marker", "ur",
     r"(?:" + _UR_HERE + r" )?(?:(?P<name1>.+?) (?:نام کا|نام کی|نام سے|کے نام سے|نام والا|نامی) )?(?:ایک |نیا |ایک "
     r"نیا )?مارکر"
     r"(?: (?:لگاؤ|لگا دو|لگادو|لگائیں|لگا دیں|لگا دیجیے|ڈالو|ڈال دو|ڈالدو|ڈالیں|بناؤ|بنا دو|بنادو|بنائیں|رکھو|رکھ "
     r"دو|ایڈ کرو|ایڈ کردو|ایڈ کر دو|شامل کرو|لگانا ہے))"
     r"(?: " + _UR_HERE + r")?(?: (?:(?:جس کا |جسکا )?نام|نام سے|نام رکھو|نام دو|کے نام سے|نام ہو|نام ہے) "
     r"(?P<name2>.+))?"),
    ("marker", "roman",
     r"(?:" + _RO_HERE + r" )?(?:(?P<name1>.+?) (?:naam ka|naam ki|naam se|ke naam se|naam wala|naam vala|name ka|"
     r"name se|"
     r"nam ka|nam se|naami) )?(?:ek |naya |new |ek naya )?marker (?:" + _RO_ADD + r"|lagana hai|lagao yahan)(?: " +
     _RO_HERE +
     r")?(?: (?:(?:jis ka |jiska )?naam|naam se|naam rakho|naam do|ke naam se|naam ho|naam hai|name|nam) "
     r"(?P<name2>.+))?"),
    ("marker", "hi",
     r"(?:" + _HI_HERE + r" )?(?:(?P<name1>.+?) (?:नाम का|नाम की|नाम से|के नाम से|नाम वाला|नामक) )?(?:एक |नया |एक "
     r"नया )?मार्कर"
     r" (?:" + _HI_ADD + r"|लगाना है)(?: " + _HI_HERE + r")?(?: (?:(?:जिसका |जिस का )?नाम|नाम से|नाम रखो|नाम दो|के "
     r"नाम से|नाम हो|नाम है)"
     r" (?P<name2>.+))?"),
    # ----- zoom in N % on the selected clip
    ("zoom_in", "en",
     r"(?:zoom|zoom in|zoom into|punch in|push in|scale up|enlarge|magnify|zoom in on|zoom on)(?: (?:on|onto|into|"
     r"in) " +
     _EN_CLIP + r")?(?: by| to)? " + _NUM + r" ?" + _PCT + r"?(?: (?:more|bigger|larger|closer))?(?: (?:on|onto|into|"
     r"in|for) " +
     _EN_CLIP + r")?"),
    ("zoom_in", "ur",
     r"(?:" + _UR_CLIP + r"(?: کو| پر| میں| پہ)? )?" + _NUM + r" ?" + _PCT + r"? (?:زوم کرو|زوم کردو|زوم کر دو|زوم "
     r"کریں|زوم ان کرو|زوم ان کردو|"
     r"زوم ان کر دو|زوم ان|زوم|بڑا کرو|بڑا کردو|بڑا کر دو|قریب کرو|قریب کردو|نزدیک کرو|نزدیک کردو|قریب لاؤ)(?: " +
     _UR_CLIP + r"(?: کو| پر| پہ))?"),
    ("zoom_in", "ur",
     r"(?:زوم ان کرو|زوم کرو|زوم ان|زوم|بڑا کرو|قریب کرو)(?: " + _UR_CLIP + r"(?: کو| پر| پہ))? " + _NUM + r" ?" +
     _PCT +
     r"?(?: " + _UR_CLIP + r"(?: کو| پر| پہ))?"),
    ("zoom_in", "roman",
     r"(?:" + _RO_CLIP + r"(?: ko| par| pe| mein| me)? )?" + _NUM + r" ?" + _PCT + r"? (?:zoom karo|zoom kardo|zoom "
     r"kar do|zoom karen|"
     r"zoom karein|zoom in karo|zoom in kardo|zoom in kar do|zoom in|zoom|bada karo|bada kardo|bada kar do|bara karo|"
     r"bara kardo|"
     r"qareeb karo|qareeb kardo|nazdeek karo|nazdeek kardo|paas karo|paas kardo|qareeb lao)(?: " + _RO_CLIP +
     r"(?: ko| par| pe))?"),
    ("zoom_in", "roman",
     r"(?:zoom in karo|zoom karo|zoom kardo|zoom in|zoom|bada karo|bara karo|qareeb karo|paas karo)(?: " + _RO_CLIP +
     r"(?: ko| par| pe))? " +
     _NUM + r" ?" + _PCT + r"?(?: " + _RO_CLIP + r"(?: ko| par| pe))?"),
    ("zoom_in", "hi",
     r"(?:" + _HI_CLIP + r"(?: को| पर| में| पे)? )?" + _NUM + r" ?" + _PCT + r"? (?:ज़ूम करो|ज़ूम कर दो|ज़ूम करदो|"
     r"ज़ूम करें|ज़ूम इन करो|"
     r"ज़ूम इन कर दो|ज़ूम इन|ज़ूम|बड़ा करो|बड़ा कर दो|बड़ा करदो|पास करो|पास कर दो|नज़दीक करो|नज़दीक कर दो|पास लाओ|"
     r"करीब करो|क़रीब करो)"
     r"(?: " + _HI_CLIP + r"(?: को| पर| पे))?"),
    ("zoom_in", "hi",
     r"(?:ज़ूम इन करो|ज़ूम करो|ज़ूम कर दो|ज़ूम इन|ज़ूम|बड़ा करो|पास करो|करीब करो)(?: " + _HI_CLIP +
     r"(?: को| पर| पे))? " + _NUM + r" ?" + _PCT +
     r"?(?: " + _HI_CLIP + r"(?: को| पर| पे))?"),
    ("zoom_out", "en",
     r"(?:zoom out|zoom back|pull out|pull back|scale down|shrink|zoom out of|zoom out on)(?: (?:of|on|from) " +
     _EN_CLIP +
     r")?(?: by| to)? " + _NUM + r" ?" + _PCT + r"?(?: (?:on|from|of|for) " + _EN_CLIP + r")?"),
    ("zoom_out", "ur",
     r"(?:" + _UR_CLIP + r"(?: کو| پر| میں| پہ)? )?" + _NUM + r" ?" + _PCT + r"? (?:زوم آؤٹ کرو|زوم آؤٹ کردو|زوم آؤٹ "
     r"کر دو|زوم آؤٹ|"
     r"چھوٹا کرو|چھوٹا کردو|چھوٹا کر دو|پیچھے کرو|پیچھے کردو|دور کرو|دور کردو|پیچھے لے جاؤ)(?: " + _UR_CLIP +
     r"(?: کو| پر| پہ))?"),
    ("zoom_out", "ur", r"(?:زوم آؤٹ کرو|زوم آؤٹ|چھوٹا کرو|دور کرو|پیچھے کرو)(?: " + _UR_CLIP + r"(?: کو| پر| پہ))? " +
     _NUM + r" ?" + _PCT + r"?"),
    ("zoom_out", "roman",
     r"(?:" + _RO_CLIP + r"(?: ko| par| pe| mein| me)? )?" + _NUM + r" ?" + _PCT + r"? (?:zoom out karo|zoom out "
     r"kardo|zoom out kar do|"
     r"zoom out|chhota karo|chota karo|chhota kardo|chota kardo|chhota kar do|peeche karo|piche karo|peeche kardo|"
     r"door karo|dur karo|"
     r"door kardo|peeche le jao)(?: " + _RO_CLIP + r"(?: ko| par| pe))?"),
    ("zoom_out", "roman", r"(?:zoom out karo|zoom out kardo|zoom out|chhota karo|chota karo|door karo|peeche "
     r"karo)(?: " + _RO_CLIP + r"(?: ko| par| pe))? " + _NUM + r" ?" + _PCT + r"?"),
    ("zoom_out", "hi",
     r"(?:" + _HI_CLIP + r"(?: को| पर| में| पे)? )?" + _NUM + r" ?" + _PCT + r"? (?:ज़ूम आउट करो|ज़ूम आउट कर दो|ज़ूम "
     r"आउट करदो|ज़ूम आउट|"
     r"छोटा करो|छोटा कर दो|छोटा करदो|पीछे करो|पीछे कर दो|दूर करो|दूर कर दो|पीछे ले जाओ)(?: " + _HI_CLIP +
     r"(?: को| पर| पे))?"),
    ("zoom_out", "hi", r"(?:ज़ूम आउट करो|ज़ूम आउट|छोटा करो|दूर करो|पीछे करो)(?: " + _HI_CLIP + r"(?: को| पर| पे))? " +
     _NUM + r" ?" + _PCT + r"?"),
    # ----- go to MM:SS
    ("go_to", "en", _EN_GO + r"(?: (?:to|at|on|forward to|back to|ahead to))? (?:minute |time |timecode |position )?"
     + _TIME + r"(?: (?:please|now|mark|point))?"),
    ("go_to", "en", r"(?:at|to) " + _TIME),
    ("go_to", "ur",
     _TIME + r"(?: (?:پر|پہ|تک|والے وقت پر|کے وقت پر|والی جگہ پر|منٹ پر|پر لے))? (?:جاؤ|جائیں|جاو|جاؤں|چلو|چلیں|لے "
     r"جاؤ|لے چلو|پہنچو|پہنچاؤ|"
     r"جمپ کرو|جمپ کردو|جانا ہے|چلنا ہے|لے آؤ|آؤ|پلے ہیڈ رکھو|پلے ہیڈ لے جاؤ|پلے ہیڈ لگاؤ|پلے ہیڈ کرو|کرسر رکھو|کرسر "
     r"لے جاؤ)"),
    ("go_to", "ur", r"(?:جاؤ|چلو|جمپ کرو|لے جاؤ|لے چلو|پلے ہیڈ لے جاؤ|پلے ہیڈ رکھو) " + _TIME + r"(?: (?:پر|پہ|تک))?"),
    ("go_to", "roman",
     _TIME + r"(?: (?:par|pe|pr|tak|wale waqt par|ke waqt par|wali jagah par|minute par|minute pe|pe le|par le))? "
     r"(?:jao|jaen|jayen|jaao|"
     r"jaun|chalo|chalen|chalein|le jao|le chalo|lejao|pahuncho|pohncho|pahunchao|jump karo|jump kardo|jana hai|"
     r"chalna hai|le aao|aao|"
     r"playhead rakho|playhead le jao|playhead lagao|playhead karo|cursor rakho|cursor le jao|seek karo)"),
    ("go_to", "roman", r"(?:jao|chalo|jump karo|le jao|le chalo|playhead le jao|playhead rakho|seek karo) " + _TIME +
     r"(?: (?:par|pe|pr|tak))?"),
    ("go_to", "hi",
     _TIME + r"(?: (?:पर|पे|तक|वाले समय पर|के समय पर|वाली जगह पर|मिनट पर|मिनट पे|पे ले|पर ले))? (?:जाओ|जाएं|जाएँ|"
     r"जाइए|जाऊं|चलो|चलें|चलिए|"
     r"ले जाओ|ले चलो|लेजाओ|पहुँचो|पहुंचो|पहुँचाओ|पहुंचाओ|जंप करो|जंप कर दो|जाना है|चलना है|ले आओ|आओ|प्लेहेड रखो|"
     r"प्लेहेड ले जाओ|प्लेहेड लगाओ|"
     r"प्लेहेड करो|कर्सर रखो|कर्सर ले जाओ|सीक करो)"),
    ("go_to", "hi", r"(?:जाओ|चलो|जंप करो|ले जाओ|ले चलो|प्लेहेड ले जाओ|प्लेहेड रखो|सीक करो) " + _TIME +
     r"(?: (?:पर|पे|तक))?"),
    # ----- add captions / transcribe the selected clip
    ("captions", "en",
     r"(?:add|make|create|generate|put|insert|give me|do|auto|turn on|write|get|produce|build|burn in|burn) (?:the |"
     r"some |me |auto |"
     r"automatic |word highlighted |highlighted |animated )?" + _EN_CAPTIONS + r"(?: (?:to|on|for|of|onto|in|from) " +
     _EN_CLIP +
     r"| (?:here|now|please))?"),
    ("captions", "en", r"(?:caption|subtitle|auto caption) " + _EN_CLIP),
    ("captions", "en", r"(?:auto |automatic )?" + _EN_CAPTIONS + r"(?: (?:on|for|please|now))?(?: " + _EN_CLIP + r")?"),
    ("captions", "ur",
     r"(?:" + _UR_CLIP + r"(?: پر| کے| میں| کو| پہ| کے لیے| کیلئے)? )?(?:آٹو |خودکار )?" + _UR_CAPTIONS + r"(?: " +
     _UR_ADD +
     r"| لکھو| لکھ دو| لکھدو| دو| لگانے ہیں| لگانا ہے| چاہیے| چاہئیں)(?: " + _UR_CLIP + r"(?: پر| پہ| کے لیے| کیلئے| "
     r"میں))?"),
    ("captions", "roman",
     r"(?:" + _RO_CLIP + r"(?: par| pe| ke| mein| me| ko| ke liye| keliye| k liye)? )?(?:auto |khudkar |automatic )?"
     + _RO_CAPTIONS +
     r"(?: " + _RO_ADD + r"| likho| likh do| likhdo| do| lagane hain| lagana hai| chahiye| chahiyen| chahiye hain| "
     r"generate karo| create karo)(?: " +
     _RO_CLIP + r"(?: par| pe| ke liye| keliye| mein| me))?"),
    ("captions", "hi",
     r"(?:" + _HI_CLIP + r"(?: पर| के| में| को| पे| के लिए| केलिए)? )?(?:ऑटो |स्वचालित |अपने आप )?" + _HI_CAPTIONS +
     r"(?: " + _HI_ADD +
     r"| लिखो| लिख दो| लिखदो| दो| लगाने हैं| लगाना है| चाहिए| चाहिये| जनरेट करो| बना दो)(?: " + _HI_CLIP +
     r"(?: पर| पे| के लिए| में))?"),
    ("transcribe", "en",
     r"(?:transcribe|transcript)(?: " + _EN_CLIP + r"| it| this| that| the audio| the sound| the talk| the speech| "
     r"the media| the video)?"
     r"(?: (?:offline|please|now|with whisper|locally))?"),
    ("transcribe", "en",
     r"(?:make|create|get|generate|write|produce|do|give me|build) (?:a |the |me a |an )?(?:offline |full |whisper "
     r")?(?:transcript|"
     r"transcription)(?: (?:of|for|from) " + _EN_CLIP + r"| of (?:it|this|that|the talk|the audio|the speech|the "
     r"video))?"),
    ("transcribe", "en", r"(?:speech to text|speech to text (?:on|for) " + _EN_CLIP + r"|convert (?:the )?(?:speech|"
     r"audio|sound) to text|turn (?:the )?(?:speech|audio|talk) into text)"),
    ("transcribe", "ur",
     r"(?:" + _UR_CLIP + r"(?: کو| کا| کی| کے| پر| سے)? )?(?:ٹرانسکرائب کرو|ٹرانسکرائب کردو|ٹرانسکرائب کر دو|"
     r"ٹرانسکرائب کریں|ٹرانسکرپٹ بناؤ|"
     r"ٹرانسکرپٹ بنا دو|ٹرانسکرپٹ بنادو|ٹرانسکرپٹ بنائیں|ٹرانسکرپٹ نکالو|ٹرانسکرپٹ نکال دو|ٹرانسکرپٹ لکھو|ٹرانسکرپٹ "
     r"چاہیے|ٹرانسکرپشن کرو|تحریر میں بدلو|"
     r"تحریر بناؤ|الفاظ لکھو|باتیں لکھو|بات لکھو|تقریر لکھو|آواز کو لکھو|آواز لکھو|لکھ کر دو|لکھ دو|ٹیکسٹ بناؤ|ٹیکسٹ "
     r"میں بدلو|سپیچ ٹو ٹیکسٹ کرو)"),
    ("transcribe", "roman",
     r"(?:" + _RO_CLIP + r"(?: ko| ka| ki| ke| par| se)? )?(?:transcribe karo|transcribe kardo|transcribe kar do|"
     r"transcribe karen|"
     r"transcribe karein|transcript banao|transcript bana do|transcript banado|transcript banayen|transcript nikalo|"
     r"transcript nikal do|"
     r"transcript likho|transcript chahiye|transcription karo|tehreer mein badlo|tehreer banao|alfaz likho|alfaaz "
     r"likho|baatein likho|"
     r"baat likho|taqreer likho|awaz ko likho|awaaz ko likho|awaz likho|likh kar do|likh do|likhdo|text banao|text "
     r"mein badlo|"
     r"text me badlo|speech to text karo|speech ko text banao)"),
    ("transcribe", "hi",
     r"(?:" + _HI_CLIP + r"(?: को| का| की| के| पर| से)? )?(?:ट्रांसक्राइब करो|ट्रांसक्राइब कर दो|ट्रांसक्राइब करदो|"
     r"ट्रांसक्राइब करें|ट्रांसक्रिप्ट बनाओ|"
     r"ट्रांसक्रिप्ट बना दो|ट्रांसक्रिप्ट बनादो|ट्रांसक्रिप्ट बनाएं|ट्रांसक्रिप्ट निकालो|ट्रांसक्रिप्ट निकाल दो|"
     r"ट्रांसक्रिप्ट लिखो|ट्रांसक्रिप्ट चाहिए|"
     r"ट्रांसक्रिप्शन करो|लिप्यंतरण करो|लिखित में बदलो|शब्द लिखो|बातें लिखो|बात लिखो|भाषण लिखो|आवाज़ को लिखो|आवाज को "
     r"लिखो|आवाज़ लिखो|"
     r"आवाज लिखो|लिख कर दो|लिख दो|लिखदो|टेक्स्ट बनाओ|टेक्स्ट में बदलो|स्पीच टू टेक्स्ट करो|स्पीच को टेक्स्ट बनाओ)"),
    # ----- undo
    ("undo", "en",
     r"(?:undo|un do)(?: (?:that|this|it|please|now|the last (?:change|step|edit|thing|one|action)|last|the last|"
     r"everything|once))?"),
    ("undo", "en", r"(?:take (?:that|it|this) back|go back (?:one step|a step|one)|revert(?: that| this| it| the "
     r"last change| the last step)?|oops(?: undo)?|put (?:it|that) back|cancel (?:that|the last change|the last "
     r"step))"),
    ("undo", "ur",
     r"(?:واپس کرو|واپس کردو|واپس کر دو|واپس کریں|واپس لو|واپس لے لو|واپس لے آؤ|واپس لاؤ|انڈو کرو|انڈو کردو|انڈو کر "
     r"دو|انڈو کریں|انڈو|"
     r"ان ڈو کرو|پیچھے جاؤ|ایک قدم پیچھے|ایک قدم پیچھے جاؤ|پچھلا قدم واپس|پچھلا قدم واپس کرو|آخری تبدیلی واپس کرو|"
     r"آخری تبدیلی ہٹاؤ|"
     r"پچھلی تبدیلی واپس کرو|پچھلی تبدیلی ہٹاؤ|یہ واپس کرو|اسے واپس کرو|اس کو واپس کرو|وہ واپس کرو|غلطی ہوگئی واپس "
     r"کرو|غلطی ہو گئی واپس کرو|"
     r"پہلے جیسا کرو|پہلے والا واپس لاؤ|جیسا تھا ویسا کرو)"),
    ("undo", "roman",
     r"(?:wapas karo|wapas kardo|wapas kar do|wapas karen|wapas karein|wapis karo|wapis kardo|wapis kar do|wapas lo|"
     r"wapas le lo|wapas le aao|"
     r"wapas lao|wapis lao|undo karo|undo kardo|undo kar do|undo karen|undo karein|undo|un do karo|peeche jao|piche "
     r"jao|ek kadam peeche|"
     r"ek kadam piche|ek qadam peeche|ek kadam peeche jao|pichla kadam wapas|pichla kadam wapas karo|pichla qadam "
     r"wapas karo|"
     r"aakhri tabdeeli wapas karo|akhri tabdeeli wapas karo|aakhri badlav wapas karo|akhri badlav wapas karo|pichli "
     r"tabdeeli wapas karo|"
     r"pichla badlav wapas karo|pichli tabdeeli hatao|ye wapas karo|yeh wapas karo|ise wapas karo|isko wapas karo|is "
     r"ko wapas karo|"
     r"wo wapas karo|woh wapas karo|galti hogayi wapas karo|galti ho gayi wapas karo|ghalti hogayi wapas karo|pehle "
     r"jaisa karo|"
     r"pehle wala wapas lao|pahle jaisa karo|jaisa tha waisa karo|jaisa tha vaisa karo|purvavat karo)"),
    ("undo", "hi",
     r"(?:वापस करो|वापस कर दो|वापस करदो|वापस करें|वापस लो|वापस ले लो|वापस ले आओ|वापस लाओ|अनडू करो|अनडू कर दो|अनडू "
     r"करदो|अनडू करें|अनडू|"
     r"अन डू करो|पीछे जाओ|एक कदम पीछे|एक कदम पीछे जाओ|पिछला कदम वापस|पिछला कदम वापस करो|आखिरी बदलाव वापस करो|आख़िरी "
     r"बदलाव वापस करो|"
     r"आखिरी बदलाव हटाओ|पिछला बदलाव वापस करो|पिछला बदलाव हटाओ|यह वापस करो|ये वापस करो|इसे वापस करो|इसको वापस करो|वो "
     r"वापस करो|वह वापस करो|"
     r"गलती हो गई वापस करो|गलती हो गयी वापस करो|ग़लती हो गई वापस करो|पहले जैसा करो|पहले वाला वापस लाओ|जैसा था वैसा "
     r"करो|पूर्ववत करो)"),
    # ----- export
    ("export", "en",
     r"(?:export|render|output|bounce|render out|export out)(?: (?:the|this|my|our))?(?: (?:video|film|edit|sequence|"
     r"movie|project|"
     r"timeline|final video|final cut|final|it|out|now|everything|the whole thing|all of it|file))?(?: (?:as|to|"
     r"into) (?:a |an |one )?"
     r"(?:mp4|video|file|movie|mp4 file|video file))?(?: (?:now|please))?"),
    ("export", "en", r"(?:make|produce|create|build|give me|save) (?:the |a |my )?(?:final |finished |finished |"
     r"export |exported )(?:video|mp4|file|cut|movie|export)(?: (?:now|please))?"),
    ("export", "ur",
     r"(?:(?:یہ |اس |میری |ہماری |پوری )?(?:ویڈیو|فائل|ایڈٹ|پروجیکٹ|سیکوئنس|ٹائم لائن|فائنل ویڈیو|فلم|موویی|مووی)(?: "
     r"کو)? )?"
     r"(?:ایکسپورٹ کرو|ایکسپورٹ کردو|ایکسپورٹ کر دو|ایکسپورٹ کریں|ایکسپورٹ کر دیں|ایکسپورٹ|رینڈر کرو|رینڈر کردو|"
     r"رینڈر کر دو|رینڈر کریں|"
     r"فائنل بناؤ|فائنل بنا دو|فائنل ویڈیو بناؤ|فائنل ویڈیو بنا دو|فائنل کرو|فائنل کردو|ویڈیو نکالو|ویڈیو نکال دو|"
     r"باہر نکالو|ایم پی فور بناؤ|"
     r"ایم پی فور بنا دو|فائل بناؤ|فائل بنا دو|سیو کرو ویڈیو)"),
    ("export", "roman",
     r"(?:(?:ye |yeh |is |meri |hamari |poori |puri )?(?:video|file|edit|project|sequence|timeline|final video|film|"
     r"movie)(?: ko)? )?"
     r"(?:export karo|export kardo|export kar do|export karen|export karein|export kar dein|export|render karo|"
     r"render kardo|render kar do|"
     r"render karen|final banao|final bana do|final banado|final video banao|final video bana do|final karo|final "
     r"kardo|video nikalo|"
     r"video nikal do|bahar nikalo|mp4 banao|mp4 bana do|mp4 banado|file banao|file bana do|video save karo|video "
     r"file banao)"),
    ("export", "hi",
     r"(?:(?:यह |ये |इस |मेरी |हमारी |पूरी )?(?:वीडियो|फाइल|फ़ाइल|एडिट|प्रोजेक्ट|सीक्वेंस|टाइमलाइन|फाइनल वीडियो|"
     r"फिल्म|फ़िल्म|मूवी)(?: को)? )?"
     r"(?:एक्सपोर्ट करो|एक्सपोर्ट कर दो|एक्सपोर्ट करदो|एक्सपोर्ट करें|एक्सपोर्ट कर दें|एक्सपोर्ट|रेंडर करो|रेंडर कर "
     r"दो|रेंडर करदो|रेंडर करें|"
     r"फाइनल बनाओ|फाइनल बना दो|फाइनल बनादो|फाइनल वीडियो बनाओ|फाइनल वीडियो बना दो|फाइनल करो|फाइनल कर दो|वीडियो निकालो|"
     r"वीडियो निकाल दो|"
     r"बाहर निकालो|एमपी4 बनाओ|एमपी4 बना दो|फाइल बनाओ|फाइल बना दो|फ़ाइल बनाओ|वीडियो सेव करो|वीडियो फाइल बनाओ)"),
]

# A request that is clearly one of the intents but lacks its number or time: nothing is done, and the answer asks
# for the missing part (the brief: "a missing number" is an unsure case).
PARTIAL_RULES = [
    ("remove_pauses", "en", r"(?:remove|delete|cut|cut out|take out|trim|clean|clean up|clear|drop|tighten|kill|"
     r"strip)(?: all| the| every| any| those)?(?: long| dead| empty)? (?:pauses?|silences?|gaps?|dead air|quiet "
     r"parts?)(?: (?:longer|more|greater|bigger) than| over)?(?: (?:from|in|on|of) " + _EN_CLIP + r")?"),
    ("remove_pauses", "ur", r"(?:" + _UR_CLIP + r"(?: سے| کے| میں| کی| کا) )?(?:لمبے |لمبی |بڑے |سارے |سب )?" +
     _UR_PAUSE + r"(?: کو)? " + _UR_DELETE),
    ("remove_pauses", "roman", r"(?:" + _RO_CLIP + r"(?: se| ke| mein| me| ki| ka) )?(?:lambe |lambi |bade |bare |"
     r"saare |sare |sab )?" + _RO_PAUSE + r"(?: ko)? " + _RO_DELETE),
    ("remove_pauses", "hi", r"(?:" + _HI_CLIP + r"(?: से| के| में| की| का) )?(?:लंबे |लम्बे |बड़े |सारे |सब )?" +
     _HI_PAUSE + r"(?: को)? " + _HI_DELETE),
    ("zoom_in", "en", r"(?:zoom|zoom in|zoom into|punch in|push in|scale up|enlarge|magnify|zoom in on|zoom on)(?: "
     r"(?:on|onto|into|in) " + _EN_CLIP + r")?(?: (?:a bit|a little|more|closer|please))?"),
    ("zoom_in", "ur", r"(?:" + _UR_CLIP + r"(?: کو| پر| پہ)? )?(?:زوم کرو|زوم کردو|زوم کر دو|زوم ان کرو|زوم ان کردو|"
     r"زوم|بڑا کرو|قریب کرو|نزدیک کرو)(?: " + _UR_CLIP + r"(?: کو| پر| پہ))?"),
    ("zoom_in", "roman", r"(?:" + _RO_CLIP + r"(?: ko| par| pe)? )?(?:zoom karo|zoom kardo|zoom kar do|zoom in karo|"
     r"zoom in kardo|zoom in|zoom|bada karo|bara karo|qareeb karo|nazdeek karo|paas karo)(?: " + _RO_CLIP +
     r"(?: ko| par| pe))?"),
    ("zoom_in", "hi", r"(?:" + _HI_CLIP + r"(?: को| पर| पे)? )?(?:ज़ूम करो|ज़ूम कर दो|ज़ूम इन करो|ज़ूम इन कर दो|ज़ूम|"
     r"बड़ा करो|पास करो|नज़दीक करो|करीब करो)(?: " + _HI_CLIP + r"(?: को| पर| पे))?"),
    ("zoom_out", "en", r"(?:zoom out|zoom back|pull out|pull back|scale down|shrink)(?: (?:of|on|from) " + _EN_CLIP +
     r")?(?: (?:a bit|a little|more|please))?"),
    ("zoom_out", "ur", r"(?:" + _UR_CLIP + r"(?: کو| پر| پہ)? )?(?:زوم آؤٹ کرو|زوم آؤٹ کردو|زوم آؤٹ|چھوٹا کرو|دور "
     r"کرو|پیچھے کرو)"),
    ("zoom_out", "roman", r"(?:" + _RO_CLIP + r"(?: ko| par| pe)? )?(?:zoom out karo|zoom out kardo|zoom out|chhota "
     r"karo|chota karo|door karo|peeche karo)"),
    ("zoom_out", "hi", r"(?:" + _HI_CLIP + r"(?: को| पर| पे)? )?(?:ज़ूम आउट करो|ज़ूम आउट कर दो|ज़ूम आउट|छोटा करो|दूर "
     r"करो|पीछे करो)"),
    ("go_to", "en", _EN_GO + r"(?: (?:to|at|forward|back|ahead))?(?: (?:the |a )?(?:time|minute|position|there|"
     r"here))?"),
    ("go_to", "ur", r"(?:(?:وقت|منٹ|جگہ) پر )?(?:جاؤ|جائیں|چلو|جمپ کرو|لے جاؤ|لے چلو)(?: (?:وقت|منٹ|جگہ) پر)?"),
    ("go_to", "roman", r"(?:(?:waqt|minute|jagah|time) par )?(?:jao|jaen|jayen|chalo|jump karo|le jao|le chalo|seek "
     r"karo)(?: (?:waqt|minute|jagah|time) par)?"),
    ("go_to", "hi", r"(?:(?:समय|मिनट|जगह|टाइम) पर )?(?:जाओ|जाएं|चलो|जंप करो|ले जाओ|ले चलो|सीक करो)(?: (?:समय|मिनट|"
     r"जगह|टाइम) पर)?"),
]
MISSING = {
    "remove_pauses": "I need the length: remove pauses longer than how many seconds?",
    "zoom_in": "I need the amount: zoom in by how many percent?",
    "zoom_out": "I need the amount: zoom out by how many percent?",
    "go_to": "I need the time: go to which minute and second (MM:SS)?",
}

# One example per intent and script: the answers offer the nearest of these; the panel shows a few as hints.
EXAMPLES = {
    "remove_pauses": [("en", "remove pauses longer than 1 second"), ("ur", "ایک سیکنڈ سے لمبے وقفے ہٹاؤ"),
                      ("roman", "1 second se lambe pause hatao"), ("hi", "एक सेकंड से लंबे विराम हटाओ")],
    "delete_clip": [("en", "delete the selected clip"), ("ur", "کلپ ہٹاؤ"), ("roman", "clip hatao"),
                    ("hi", "क्लिप हटाओ")],
    "split": [("en", "split here"), ("ur", "یہاں سے کاٹو"), ("roman", "yahan se kaato"), ("hi", "यहाँ से काटो")],
    "mute": [("en", "mute the clip"), ("ur", "آواز بند کرو"), ("roman", "awaz band karo"), ("hi", "आवाज़ बंद करो")],
    "unmute": [("en", "unmute the clip"), ("ur", "آواز چالو کرو"), ("roman", "awaz chalu karo"),
               ("hi", "आवाज़ चालू करो")],
    "marker": [("en", "add a marker here called Intro"), ("ur", "یہاں مارکر لگاؤ"), ("roman", "yahan marker lagao"),
               ("hi", "यहाँ मार्कर लगाओ")],
    "zoom_in": [("en", "zoom in 20% on the clip"), ("ur", "20 فیصد زوم کرو"), ("roman", "20 percent zoom karo"),
                ("hi", "20 प्रतिशत ज़ूम करो")],
    "zoom_out": [("en", "zoom out 10%"), ("ur", "10 فیصد زوم آؤٹ کرو"), ("roman", "10 percent zoom out karo"),
                 ("hi", "10 प्रतिशत ज़ूम आउट करो")],
    "go_to": [("en", "go to 1:30"), ("ur", "1:30 پر جاؤ"), ("roman", "1:30 par jao"), ("hi", "1:30 पर जाओ")],
    "captions": [("en", "add captions"), ("ur", "کیپشن لگاؤ"), ("roman", "captions lagao"), ("hi", "कैप्शन लगाओ")],
    "transcribe": [("en", "transcribe the clip"), ("ur", "کلپ ٹرانسکرائب کرو"), ("roman", "clip transcribe karo"),
                   ("hi", "क्लिप ट्रांसक्राइब करो")],
    "undo": [("en", "undo"), ("ur", "واپس کرو"), ("roman", "undo karo"), ("hi", "वापस करो")],
    "export": [("en", "export the video"), ("ur", "ویڈیو ایکسپورٹ کرو"), ("roman", "video export karo"),
               ("hi", "वीडियो एक्सपोर्ट करो")],
}
INTENT_TITLES = {"remove_pauses": "remove pauses", "delete_clip": "delete the clip", "split": "split at the playhead",
                 "mute": "mute the clip", "unmute": "unmute the clip", "marker": "add a marker", "zoom_in": "zoom in",
                 "zoom_out": "zoom out", "go_to": "go to a time", "captions": "add captions",
                 "transcribe": "transcribe",
                 "undo": "undo", "export": "export"}


def _fold_pattern(pattern: str) -> str:
    """A rule's pattern through the same letter folding as the text, without the casefold (which would turn the
    "(?P<name>" syntax into "(?p<name>"): the Latin in the rules is lower case already."""
    return fold_script(unicodedata.normalize("NFKC", pattern)).translate(_LETTERS)


def _compile(rules) -> list:
    return [(intent, language, re.compile(_fold_pattern(pattern))) for intent, language, pattern in rules]


_RULES = _compile(RULES)
_PARTIAL = _compile(PARTIAL_RULES)


# ----------------------------------------------------------------------------- from a match to a command
def _name_of(match) -> str:
    for key, value in match.groupdict().items():
        if key.startswith("name") and value:
            return value.strip()
    return ""


def _original_case(name: str, text: str) -> str:
    """The marker name as the owner typed it (the rules see it lower-case); the folded form when it cannot be found."""
    normalized = normalize(text)
    found = re.search(re.escape(name), normalized, re.IGNORECASE)
    if found is None:
        return name
    # Latin names keep their capitals: find the same words, case-insensitively, in the lightly cleaned original.
    light = " ".join(re.sub(r"[^\w\s:%.]", " ", unicodedata.normalize("NFKC", text)).split())
    hit = re.search(re.escape(name), light, re.IGNORECASE)
    return hit.group(0) if hit else name


def _build(intent: str, language: str, match, text: str) -> QuickCommand | NotUnderstood:
    groups = match.groupdict()
    if intent == "remove_pauses":
        seconds = number_of(groups["num"])
        if seconds is None or not PAUSE_SECONDS[0] <= seconds <= PAUSE_SECONDS[1]:
            low, high = PAUSE_SECONDS
            return NotUnderstood(text, f"Pauses can be found from {low:g} to {high:g} seconds.",
                                 nearest_examples(text, intent), "missing_number")
        ms = int(round(seconds * 1000))
        return QuickCommand(intent, "timeline.extract_many", {"ranges": f"@pauses:{ms}"},
                            f"Remove every pause longer than {seconds:g} s from the selected clip (one undo).",
                            language, text)
    if intent == "delete_clip":
        ripple = bool(re.search(r"ripple|close the gap", match.group(0)))
        return QuickCommand(intent, "clip.remove", {"clip_id": "@selected_clip", "ripple": ripple},
                            "Delete the selected clip" + (" and close the gap." if ripple else "."), language, text)
    if intent == "split":
        return QuickCommand(intent, "clip.split", {"clip_id": "@selected_clip", "position_ms": "@playhead"},
                            "Split the clip at the playhead.", language, text)
    if intent == "mute":
        return QuickCommand(intent, "audio.clip", {"clip_id": "@selected_clip", "gain_db": MUTE_DB},
                            "Mute the selected clip's sound.", language, text)
    if intent == "unmute":
        return QuickCommand(intent, "audio.clip", {"clip_id": "@selected_clip", "gain_db": 0.0},
                            "Turn the selected clip's sound back on.", language, text)
    if intent == "marker":
        name = _name_of(match)
        if name:
            name = _original_case(name, text)[:80]
            return QuickCommand(intent, "marker.add", {"position_ms": "@playhead", "name": name},
                                f'Add a marker named "{name}" at the playhead.', language, text)
        return QuickCommand(intent, "marker.add", {"position_ms": "@playhead", "name": "@next_marker_name"},
                            "Add a marker at the playhead.", language, text)
    if intent in ("zoom_in", "zoom_out"):
        percent = number_of(groups["num"])
        if percent is None or not ZOOM_PERCENT[0] <= percent <= ZOOM_PERCENT[1]:
            return NotUnderstood(text, f"Zoom takes {ZOOM_PERCENT[0]} to {ZOOM_PERCENT[1]} percent.",
                                 nearest_examples(text, intent), "missing_number")
        scale = round(1 + percent / 100, 3) if intent == "zoom_in" else round(max(0.05, 1 - percent / 100), 3)
        way = "in" if intent == "zoom_in" else "out"
        return QuickCommand(intent, "clip.transform", {"clip_id": "@selected_clip", "values": {"scale": scale}},
                            f"Zoom {way} {percent:g} % on the selected clip (scale {scale:.2f}).", language, text)
    if intent == "go_to":
        ms = time_of(groups["time"])
        if ms is None:
            return NotUnderstood(text, "The time must be minutes:seconds, such as 1:30.",
                                 nearest_examples(text, intent), "missing_number")
        return QuickCommand(intent, "window.go_to", {"position_ms": ms}, f"Go to {clock(ms)}.", language, text)
    if intent == "captions":
        return QuickCommand(intent, "ui.auto_captions_transcribe_word_highlighted_captions", {},
                            "Open Auto Captions: transcribe the selected clip and add word-highlighted captions.",
                            language, text)
    if intent == "transcribe":
        return QuickCommand(intent, "ui.transcribe_media_offline_whisper", {},
                            "Open Transcribe Media Offline (Whisper) for the selected clip's media.", language, text)
    if intent == "undo":
        return QuickCommand(intent, "history.undo", {}, "Undo the last change.", language, text)
    if intent == "export":
        return QuickCommand(intent, "ui.export_media_video_or_sound_only_mp3_wav", {}, "Open Export Media.",
                            language, text)
    raise ValueError(f"No builder for intent {intent}")  # pragma: no cover - every rule's intent is listed above


def script_of(text: str) -> str:
    """"ur" for Arabic-script text, "hi" for Devanagari, "latin" for the rest (English or Roman Urdu / Hindi)."""
    for character in text:
        code = ord(character)
        if 0x0600 <= code <= 0x06FF or 0x0750 <= code <= 0x077F or 0xFB50 <= code <= 0xFEFF:
            return "ur"
        if 0x0900 <= code <= 0x097F:
            return "hi"
    return "latin"


def nearest_examples(text: str, intent: str = "", count: int = 3) -> tuple:
    """The examples closest to the request: of ``intent`` when known, else by shared words, in the request's script
    (Latin requests get English and Roman examples)."""
    script = script_of(text)
    wanted = ("en", "roman") if script == "latin" else (script,)
    if intent:
        return tuple(example for language, example in EXAMPLES[intent] if language in wanted)[:count]
    words = set(normalize(text).split())
    scored = []
    for order, (name, examples) in enumerate(EXAMPLES.items()):
        for language, example in examples:
            if language not in wanted:
                continue
            shared = len(words & set(normalize(example).split()))
            scored.append((-shared, language != wanted[0], order, name, example))
    scored.sort()
    chosen, seen = [], set()
    for _shared, _other, _order, name, example in scored:   # One example per intent: three different things to try.
        if name not in seen:
            seen.add(name)
            chosen.append(example)
        if len(chosen) == count:
            break
    return tuple(chosen)


def understand(text: str) -> QuickCommand | NotUnderstood:
    """One request -> the command to run, or why nothing will be done (with the nearest examples)."""
    original = text
    text = normalize(text or "")
    if not text:
        return NotUnderstood(original, "Say what to do.", nearest_examples(""), "no_match")
    found = {}
    for intent, language, pattern in _RULES:
        match = pattern.fullmatch(text)
        if match is None:
            continue
        built = _build(intent, language, match, original)
        key = (intent, repr(sorted(built.args.items()))) if isinstance(built, QuickCommand) else (intent, "unsure")
        found.setdefault(key, built)
    if len(found) == 1:
        return next(iter(found.values()))
    if len(found) > 1:
        names = sorted({INTENT_TITLES[key[0]] for key in found})
        if len(names) == 1:
            names = [INTENT_TITLES[next(iter(found))[0]] + " (with two different values)"]
        return NotUnderstood(original, f"This could mean more than one thing: {' or '.join(names)}.",
                             nearest_examples(original), "ambiguous")
    for intent, _language, pattern in _PARTIAL:
        if pattern.fullmatch(text):
            return NotUnderstood(original, MISSING[intent], nearest_examples(original, intent), "missing_number")
    return NotUnderstood(original, f'I did not understand "{original.strip()}".', nearest_examples(original),
                         "no_match")


def reachable_commands() -> set:
    """Every command id a rule can produce (for the owner-only check)."""
    return set(COMMANDS)


# ----------------------------------------------------------------------------- running one in the window
class QuickRunner:
    """Carries a QuickCommand out in ``host`` (the main window, or any object with ``editor`` and, when it has
    them, ``selected_clip_ids()``, ``playhead_ms()``, ``_seek_timeline(ms)``, ``_after_edit(revision, clips)``,
    ``_start_job(...)``, ``job`` and ``commands``). Project commands run through command_layer.run with source
    "quick" inside one undo group; errors come back as ValueError with a plain sentence."""

    def __init__(self, host):
        self.host = host

    @property
    def editor(self):
        return self.host.editor

    # ----- the window's context
    def playhead(self) -> int:
        getter = getattr(self.host, "playhead_ms", None)
        return int(getter()) if callable(getter) else 0

    def selected_clip(self) -> str:
        """The selected clip, else the clip under the playhead (picture tracks first)."""
        getter = getattr(self.host, "selected_clip_ids", None)
        ids = list(getter()) if callable(getter) else []
        project = self.editor.project
        for clip_id in ids:
            try:
                project.clip(clip_id)
                return clip_id
            except ValueError:
                continue
        at = self.playhead()
        under = [clip for clip in project.clips
                 if clip.start_ms <= at < clip.end_ms and not getattr(clip, "is_group", False)]
        under.sort(key=lambda clip: (project.track(clip.track_id).kind != "Video", clip.track_id))
        if under:
            return under[0].id
        raise ValueError("Select a clip first, or put the playhead on one.")

    def resolve(self, command: QuickCommand) -> dict:
        """The arguments with the window's selection and playhead filled in (pauses are found separately)."""
        args = {}
        for key, value in command.args.items():
            if value == "@selected_clip":
                value = self.selected_clip()
            elif value == "@playhead":
                value = self.playhead()
            elif value == "@next_marker_name":
                value = f"Marker {len(self.editor.project.markers) + 1}"
            args[key] = value
        return args

    # ----- running
    def _apply(self, operation):
        editor = self.editor
        revision, clips_before = editor.revision, len(editor.project.clips)
        with command_layer.source(editor, "quick"):
            result = operation()
        after = getattr(self.host, "_after_edit", None)
        if callable(after):
            after(revision, clips_before)
        return result

    def _run_registered(self, command: QuickCommand, args: dict):
        import command_catalog
        command_catalog.install_commands()  # The registry, when the window has not filled it yet (tests, tools).
        editor = self.editor
        label = f"Quick command: {COMMANDS.get(command.command, command.command)}"
        with command_layer.group(editor, label):
            return command_layer.run(editor, command.command, args, source_name="quick")

    def _trigger(self, command_id: str, title: str) -> None:
        manager = getattr(self.host, "commands", None)
        for item in getattr(manager, "commands", ()) or ():
            if item.id == command_id:
                item.action.trigger()
                return
        raise ValueError(f"This window has no '{title}' command.")

    def run(self, command, *, done=None) -> str:
        """Run ``command`` now; returns a plain sentence of what happened. For "remove pauses" with a host that runs
        jobs the pauses are found in the background and ``done(sentence)`` is called afterwards."""
        if isinstance(command, NotUnderstood):
            raise ValueError(command.sentence)
        name = command.command
        if name not in COMMANDS:
            raise ValueError(f"'{name}' is not a quick command.")
        if name == "window.go_to":
            ms = int(command.args["position_ms"])
            limit = self.editor.project.duration_ms
            seek = getattr(self.host, "_seek_timeline", None) or getattr(self.host, "seek", None)
            if not callable(seek):
                raise ValueError("This window cannot move the playhead.")
            seek(min(ms, limit))
            note = "" if ms <= limit else f" The sequence ends at {clock(limit)}."
            return f"Went to {clock(min(ms, limit))}.{note}"
        if name == "history.undo":
            editor = self.editor
            if not editor.can_undo:
                raise ValueError("There is nothing to undo.")
            labels, index = editor.history()
            label = labels[index] if 0 <= index < len(labels) else "the last change"
            self._apply(editor.undo)
            return f"Undone: {label}."
        if name.startswith("ui."):
            self._trigger(name[3:], COMMANDS[name])
            return command.sentence
        if command.intent == "remove_pauses":
            return self._remove_pauses(command, done)
        args = self.resolve(command)
        self._apply(lambda: self._run_registered(command, args))
        return _done_sentence(command)

    def _remove_pauses(self, command: QuickCommand, done) -> str:
        from pause_cleanup import find_pauses
        ms = int(command.args["ranges"].split(":")[1])
        clip_id = self.selected_clip()
        editor = self.editor
        revision = editor.revision
        seconds = ms / 1000

        def finish(pauses) -> str:
            if editor.revision != revision:
                raise ValueError("The timeline changed while the pauses were being found. Say it again.")
            ranges = [list(item) for item in pauses]
            if not ranges:
                return f"No pause longer than {seconds:g} s in the selected clip. Nothing was changed."
            self._apply(lambda: self._run_registered(command, {"ranges": ranges}))
            removed = sum(end - start for start, end in ranges) / 1000
            return (f"Removed {len(ranges)} pause(s) longer than {seconds:g} s ({removed:.1f} s in all). "
                    "One undo brings them back.")

        start_job = getattr(self.host, "_start_job", None)
        if callable(start_job) and done is not None:
            if getattr(self.host, "job", None):
                raise ValueError("Wait for the current job first.")
            from project import Project
            snapshot = Project.from_dict(editor.project.to_dict())

            def succeeded(pauses):
                try:
                    done(finish(pauses))
                except ValueError as error:
                    done(str(error))
            start_job(lambda cancel, _progress: find_pauses(snapshot, clip_id, min_pause_ms=ms, cancel_event=cancel),
                      succeeded, "Finding pauses", "pauses")
            return f"Finding pauses longer than {seconds:g} s..."
        return finish(find_pauses(editor.project, clip_id, min_pause_ms=ms))


def _done_sentence(command: QuickCommand) -> str:
    return {"delete_clip": "Deleted the clip. One undo brings it back.",
            "split": "Split the clip at the playhead.",
            "mute": "The clip's sound is muted.",
            "unmute": "The clip's sound is on again.",
            "marker": command.sentence.replace("Add a marker", "Added a marker", 1),
            "zoom_in": command.sentence.replace("Zoom in", "Zoomed in", 1),
            "zoom_out": command.sentence.replace("Zoom out", "Zoomed out", 1)}.get(command.intent, command.sentence)


__all__ = ["COMMANDS", "EXAMPLES", "INTENT_TITLES", "LANGUAGES", "MUTE_DB", "NotUnderstood", "QuickCommand",
           "QuickRunner", "RULES", "clock", "nearest_examples", "normalize", "number_of", "reachable_commands",
           "script_of", "time_of", "understand"]
