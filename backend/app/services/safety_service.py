"""Deterministic dietary and allergen safety engine (DEC-05).

Implements the exact founder-approved 8-condition allergen matrix:
- Explicit user allergen conflict -> REJECT (ALLERGEN_CONFLICT).
- Verified complete, valid non-conflicting data -> PASS represented check
  (still discloses cross-contamination uncertainty).
- Incomplete / unverified populated array (`allergens_verified_complete=False`)
  -> UNKNOWN (UNKNOWN_ALLERGEN_COVERAGE); fails closed for allergic users.
- Empty allergen array (`[]`) -> UNKNOWN; fails closed for allergic users.
- Missing (`None`) allergen field -> UNKNOWN; fails closed.
- Malformed allergen field -> UNKNOWN; fails closed.
- User declares unsupported allergen -> UNKNOWN_ALLERGEN_COVERAGE; fails closed.
- Cross-contamination info unavailable -> NEVER guarantee allergen-free food.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

SUPPORTED_DIETS: frozenset[str] = frozenset({"veg", "egg", "nonveg", "jain"})

SUPPORTED_ALLERGENS: frozenset[str] = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)

ALLERGEN_SYNONYMS: dict[str, str] = {
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "egg": "egg",
    "eggs": "egg",
    "gluten": "gluten",
    "wheat": "gluten",
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "ground nut": "peanut",
    "ground nuts": "peanut",
    "ground-nut": "peanut",
    "ground-nuts": "peanut",
    "shellfish": "shellfish",
    "prawns": "shellfish",
    "prawn": "shellfish",
    "shrimp": "shellfish",
    "crustacean": "shellfish",
    "crustaceans": "shellfish",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "tree-nut": "tree_nut",
    "tree-nuts": "tree_nut",
}

AllergenDecision = Literal["ALLOWED", "ALLERGEN_CONFLICT", "UNKNOWN_ALLERGEN_COVERAGE"]

AllergenVerificationStatus = Literal[
    "NO_USER_ALLERGENS",
    "CONFIRMED_CONFLICT",
    "UNSUPPORTED_USER_ALLERGEN",
    "UNVERIFIED_MISSING_OR_MALFORMED",
    "UNVERIFIED_EMPTY_LIST",
    "UNVERIFIED_PARTIAL_LIST",
    "VERIFIED_NON_CONFLICTING",
]

DIET_STRICTNESS: dict[str, int] = {"nonveg": 0, "egg": 1, "veg": 2, "jain": 3}

# Longest / multi-word terms first so "cashew nuts" and "tree nuts" match before shorter tokens.
_ALLERGEN_TERM_MAP: tuple[tuple[str, str], ...] = (
    ("tree-nuts", "tree_nut"),
    ("tree-nut", "tree_nut"),
    ("tree nuts", "tree_nut"),
    ("tree nut", "tree_nut"),
    ("cashew nuts", "tree_nut"),
    ("cashew nut", "tree_nut"),
    ("almond nuts", "tree_nut"),
    ("almond nut", "tree_nut"),
    ("walnut nuts", "tree_nut"),
    ("walnut nut", "tree_nut"),
    ("pistachio nuts", "tree_nut"),
    ("pistachio nut", "tree_nut"),
    ("brazil nuts", "tree_nut"),
    ("brazil nut", "tree_nut"),
    ("pine nuts", "tree_nut"),
    ("pine nut", "tree_nut"),
    ("almond-milk", "tree_nut"),
    ("almond milk", "tree_nut"),
    ("cashew-milk", "tree_nut"),
    ("cashew milk", "tree_nut"),
    ("pistachios", "tree_nut"),
    ("pistachio", "tree_nut"),
    ("hazelnuts", "tree_nut"),
    ("hazelnut", "tree_nut"),
    ("macadamias", "tree_nut"),
    ("macadamia", "tree_nut"),
    ("almonds", "tree_nut"),
    ("almond", "tree_nut"),
    ("cashews", "tree_nut"),
    ("cashew", "tree_nut"),
    ("walnuts", "tree_nut"),
    ("walnut", "tree_nut"),
    ("pecans", "tree_nut"),
    ("pecan", "tree_nut"),
    ("kaaju", "tree_nut"),
    ("kaju", "tree_nut"),
    ("badaam", "tree_nut"),
    ("badam", "tree_nut"),
    ("pista", "tree_nut"),
    ("akhrot", "tree_nut"),
    ("peanut-butter", "peanut"),
    ("peanut butter", "peanut"),
    ("ground-nuts", "peanut"),
    ("ground-nut", "peanut"),
    ("ground nuts", "peanut"),
    ("ground nut", "peanut"),
    ("groundnuts", "peanut"),
    ("groundnut", "peanut"),
    ("moongfali", "peanut"),
    ("mungfali", "peanut"),
    ("moongphali", "peanut"),
    ("peanuts", "peanut"),
    ("peanut", "peanut"),
    ("crustaceans", "shellfish"),
    ("crustacean", "shellfish"),
    ("shellfish", "shellfish"),
    ("lobsters", "shellfish"),
    ("lobster", "shellfish"),
    ("prawns", "shellfish"),
    ("prawn", "shellfish"),
    ("shrimp", "shellfish"),
    ("jhinga", "shellfish"),
    ("chingri", "shellfish"),
    ("crabs", "shellfish"),
    ("crab", "shellfish"),
    ("soybeans", "soy"),
    ("soybean", "soy"),
    ("soy-milk", "soy"),
    ("soy milk", "soy"),
    ("soya-milk", "soy"),
    ("soya milk", "soy"),
    ("soya", "soy"),
    ("soy", "soy"),
    ("whole-milk", "dairy"),
    ("whole milk", "dairy"),
    ("skim-milk", "dairy"),
    ("skim milk", "dairy"),
    ("cow's milk", "dairy"),
    ("cow milk", "dairy"),
    ("lactose", "dairy"),
    ("dairy", "dairy"),
    ("doodh", "dairy"),
    ("dudh", "dairy"),
    ("paneer", "dairy"),
    ("makkhan", "dairy"),
    ("dahi", "dairy"),
    ("curd", "dairy"),
    ("ghee", "dairy"),
    ("milk", "dairy"),
    ("gluten", "gluten"),
    ("wheat", "gluten"),
    ("gehun", "gluten"),
    ("gehu", "gluten"),
    ("maida", "gluten"),
    ("atta", "gluten"),
    ("egg-whites", "egg"),
    ("egg-white", "egg"),
    ("egg whites", "egg"),
    ("egg white", "egg"),
    ("egg-yolks", "egg"),
    ("egg-yolk", "egg"),
    ("egg yolks", "egg"),
    ("egg yolk", "egg"),
    ("andey", "egg"),
    ("ande", "egg"),
    ("anda", "egg"),
    ("eggs", "egg"),
    ("egg", "egg"),
)

# Common food allergens outside the dataset's 7 canonical labels; preserved as unsupported
# so downstream safety checks fail closed without inventing canonical mappings.
_KNOWN_UNSUPPORTED_ALLERGENS: frozenset[str] = frozenset(
    {
        "seafood",
        "sesame",
        "fish",
        "mustard",
        "celery",
        "lupin",
        "sulfite",
        "sulfites",
        "sulphite",
        "sulphites",
        "mollusc",
        "molluscs",
        "mollusk",
        "mollusks",
        "buckwheat",
        "kiwi",
        "corn",
        "nut",
        "nuts",
    }
)

_KNOWN_TERM_ALT = "|".join(re.escape(term) for term, _ in _ALLERGEN_TERM_MAP)
_UNSUP_TERM_ALT = "|".join(
    re.escape(term) for term in sorted(_KNOWN_UNSUPPORTED_ALLERGENS, key=len, reverse=True)
)
_ANY_LIST_ITEM_RE = rf"(?:any\s+)?(?:{_KNOWN_TERM_ALT}|{_UNSUP_TERM_ALT})(?:\s+products?|\s+seeds?)?"
_SUFFIX_ALLERGEN_LIST_RE = re.compile(
    rf"{_ANY_LIST_ITEM_RE}(?:\s*(?:,\s*(?:and|or)\b|,|/|\band\b|\bor\b)\s*(?:also\s+|any\s+)?{_ANY_LIST_ITEM_RE})*",
    re.IGNORECASE,
)

# Shared third-party person nouns used identically across ordering-intent detection
# and third-party clause isolation so role lists cannot drift out of sync.
_THIRD_PARTY_PERSON_NOUNS: tuple[str, ...] = (
    "roommate",
    "roommates",
    "friend",
    "friends",
    "partner",
    "spouse",
    "wife",
    "husband",
    "boyfriend",
    "girlfriend",
    "son",
    "daughter",
    "child",
    "kid",
    "kids",
    "children",
    "baby",
    "mom",
    "mother",
    "dad",
    "father",
    "parent",
    "parents",
    "brother",
    "sister",
    "sibling",
    "cousin",
    "uncle",
    "aunt",
    "grandma",
    "grandmother",
    "grandpa",
    "grandfather",
    "co-worker",
    "coworker",
    "coworkers",
    "colleague",
    "colleagues",
    "neighbor",
    "neighbors",
    "neighbour",
    "neighbours",
    "boss",
    "guest",
    "guests",
    "client",
    "family",
    "teammate",
    "manager",
    "relative",
)
_THIRD_PARTY_NOUN_ALT = "|".join(re.escape(n) for n in _THIRD_PARTY_PERSON_NOUNS)
_HINGLISH_THIRD_PARTY_NOUN_ALT = (
    r"dost|friend|roommate|partner|spouse|wife|husband|bhai|brother|behen|sister|"
    r"beta|son|beti|daughter|bacha|bachche|kids?|maa|mummy|papa|dad|parents?|family|"
    r"cousin|guest|colleague|coworker|boss"
)
_THIRD_PARTY_SUBJECT_PHRASE = (
    rf"(?:(?:my|our|the|a|an)\s+(?:{_THIRD_PARTY_NOUN_ALT})"
    rf"|mer[aei]\s+(?:{_HINGLISH_THIRD_PARTY_NOUN_ALT})|someone|somebody)"
)

# Clause splitter: splits sentences, contrastive turns, and comma-separated new clauses
# (including "No dairy, mild peanut allergy", ", nor am I ...", and ", and my friend ...")
# WITHOUT breaking ordinary allergen lists like "dairy, and peanuts".
_CLAUSE_SPLIT_RE = re.compile(
    r"[.;!?\n]+"
    r"|\s*(?:,\s*)?\b(?:but|however|although|though|yet|actually|instead|lekin)\b\s*"
    r"|,\s+(?=(?:i\s+|i'?m\s+|we\s+|my\s+|strictly\s+|keep\s+it\s+|only\s+|not\s+|no\s+|"
    r"never\s+|neither\s+|nor\b|none\s+|don'?t\s+|do\s+not\s+|cannot\s+|can'?t\s+|"
    r"must\s+avoid\b|avoid\b|please\s+avoid\b|mild\s+|severe\s+|moderate\s+|slight\s+|"
    r"allergic\b|intolerant\b|celiac\b|lactose\b|ignore\b|"
    r"tell\s+me\s+(?:if|whether)\b|let\s+me\s+know\s+(?:if|whether)\b|check\s+(?:if|whether)\b|"
    r"also\s+(?:i\s+|i'?m\s+|allergic\b|cannot\b|can'?t\b|avoid\b)))"
    rf"|,\s+\b(?:and|or)\s+(?=(?:i\s+|i'?m\s+|we\s+|he\b|he's\b|she\b|she's\b|they\b|they're\b|{_THIRD_PARTY_SUBJECT_PHRASE}\b))"
    r"|\s+\b(?:and|or)\s+(?=(?:i\s+|i'?m\s+|we\s+|my\s+)(?:am\b|have\b|do\b|don'?t\b|cannot\b|can'?t\b|avoid\b|must\b|need\b|never\b|eat\b|love\b|prefer\b)|(?:mujhe|mujhko|mere|meri|mera|hum|main|mai)\b)"
    r"|(?<=\bhai)\s+\b(?:aur|and)\b\s+"
    r"|(?<=\bhain)\s+\b(?:aur|and)\b\s+",
    re.IGNORECASE,
)

_EXCEPTION_SPLIT_RE = re.compile(
    r"\b(?:except(?:\s+for)?|other\s+than|apart\s+from|aside\s+from|besides|unless)\b:?\s*",
    re.IGNORECASE,
)

_ORDERING_FOR_THIRD_PARTY_RE = re.compile(
    rf"\b(?:order(?:ing)?|buy(?:ing)?|get(?:ting)?|cart|meal|dinner|lunch|breakfast|food|dish(?:es)?)\s+"
    rf"for\s+(?:(?:me|myself|us|our\s+group)\s+(?:and|with)\s+)?"
    rf"(?:{_THIRD_PARTY_SUBJECT_PHRASE}|him|her|them)\b"
    rf"|\b(?:(?:mer[aei]\s+(?:{_HINGLISH_THIRD_PARTY_NOUN_ALT})\s+ke)|uske|unke)\s+liye\b[^.;!?\n]*\b(?:order|khana|meal|dinner|lunch|breakfast|food|dish(?:es)?)\b",
    re.IGNORECASE,
)

_UNCERTAINTY_RE = re.compile(
    r"\b(?:not\s+sure\s+(?:if|whether|about|what|which)|unsure\s+(?:if|whether|about|what|which)|"
    r"don'?t\s+know\s+(?:if|whether|about|what|which)|wondering\s+(?:if|whether)|"
    r"maybe|might\s+be|possibly|hypothetically)\b",
    re.IGNORECASE,
)

_HYPOTHETICAL_RE = re.compile(
    r"\b(?:suppose|imagining|imagine|pretend|assuming|what\s+if|"
    r"if\s+i\s+(?:had|were|was\s+to\s+be|ever\s+had|ever\s+became))\b",
    re.IGNORECASE,
)

_HISTORICAL_RE = re.compile(
    r"\bused\s+to\s+(?:be|have|eat|follow|avoid)\b",
    re.IGNORECASE,
)

_NEGATED_REPORT_RE = re.compile(
    r"\b(?:never\s+(?:said|told|diagnosed|mentioned|claimed)|"
    r"didn'?t\s+(?:say|tell|diagnose)|do\s+not\s+say|"
    r"no\s+evidence\s+(?:that|of))\b",
    re.IGNORECASE,
)

_QUOTED_SPAN_RE = r"(?:\"[^\"]+\"|(?<!\w)'(?:[^']|(?<=\w)'(?=\w))+'(?!\w))"

_QUOTED_ATTRIBUTION_BEFORE_RE = re.compile(
    rf"\b(?:he|she|they|the\s+menu|this\s+menu|menu|the\s+sign|the\s+label|"
    rf"{_THIRD_PARTY_SUBJECT_PHRASE}|"
    rf"my\s+(?:doctor|physician|nutritionist|chef|server|waiter))"
    rf"(?:,?\s+(?:who|that))?\s+"
    rf"(?:said|says|asked|joked|claimed|wrote|reads?|states?|stated|told\s+\w+)\s*[,:]?\s*{_QUOTED_SPAN_RE}",
    re.IGNORECASE,
)

_QUOTED_ATTRIBUTION_AFTER_RE = re.compile(
    rf"{_QUOTED_SPAN_RE}\s*,?\s*(?:he|she|they|{_THIRD_PARTY_SUBJECT_PHRASE})\s+"
    r"(?:said|says|asked|joked|claimed|wrote|replied|answered)\b",
    re.IGNORECASE,
)

_TP_ADVERB_OPT = r"(?:(?:also|actually|really|strictly|severely|mildly)\s+)?"
_TP_VERB_ALT = (
    r"(?:is|isn'?t|are|aren'?t|was|wasn'?t|were|weren'?t|has|hasn'?t|have|haven'?t|had|"
    r"cannot|can'?t|can\s+not|do\s+not|don'?t|does\s+not|doesn'?t|never|must|"
    r"needs?\s+to|avoids?|eats?|follows?|prefers?|gets?|reacts?(?:\s+badly)?|breaks?\s+out|suffers?)"
)

_THIRD_PARTY_CLAUSE_RE = re.compile(
    rf"\b(?:(?:for\s+)?{_THIRD_PARTY_SUBJECT_PHRASE}"
    rf"(?:(?:,?\s+(?:who|that))(?:'s\b|'ve\b|'d\b|\s+{_TP_ADVERB_OPT}{_TP_VERB_ALT}\b)"
    rf"|\s+{_TP_ADVERB_OPT}{_TP_VERB_ALT}\b)"
    rf"|(?:he|she|they)(?:'s|'re|'ve|'d)\b"
    rf"|(?:he|she|they)\s+{_TP_ADVERB_OPT}{_TP_VERB_ALT}\b)[^.;!?\n]*"
    rf"|\b(?:for\s+)?(?:mer[aei]\s+(?:{_HINGLISH_THIRD_PARTY_NOUN_ALT})|"
    r"usko|unko|usey|unhe|unhein|usse)(?:\s+(?:ko|ke\s+liye|ki))?\b"
    r"(?:(?!\b(?:aur|and|lekin)\s+(?:mujhe|mujhko|mere|meri|mera|hum|main|mai|i|we)\b)[^.;!?\n])*",
    re.IGNORECASE,
)

_TP_CONTINUATION_PREDICATE_RE = re.compile(
    rf"^{_TP_ADVERB_OPT}(?:is|isn'?t|are|aren'?t|was|wasn'?t|were|weren'?t|has|hasn'?t|"
    r"have|haven'?t|had|cannot|can'?t|can\s+not|does\s+not|doesn'?t|avoids?|eats?|prefers?|"
    r"gets?|reacts?(?:\s+badly)?|breaks?\s+out|suffers?)\b",
    re.IGNORECASE,
)

_NOR_CONTINUATION_RE = re.compile(r"^\s*nor\b", re.IGNORECASE)

_QUESTION_START_RE = re.compile(
    r"^(?:is\s+(?:this|it|that|there)|are\s+(?:these|there|they)|does\s+(?:this|it|that)|"
    r"do\s+(?:these|they|you|i)|can\s+you|could\s+you|would\s+you|should\s+i|what\b|which\b|how\b|"
    r"(?:tell\s+me|let\s+me\s+know|check|confirm|verify|find\s+out|see|i\s+wonder)\s+(?:if|whether)\b)",
    re.IGNORECASE,
)

_REPORTED_QUESTION_RE = re.compile(
    r"\b(?:asked|wondered|wondering)\s+(?:me\s+)?(?:if|whether)\b"
    rf"|\basked\s+{_QUOTED_SPAN_RE}",
    re.IGNORECASE,
)

# Explicit "neither ... nor ..." spans (consumed whole so neither branch fires and "nor" is never captured).
_NEITHER_NOR_DIET_RE = re.compile(
    r"\bneither\b[^,.;!?\n]{0,40}?\bnor\b[^,.;!?\n]{0,40}?\b(?:non[- ]?veg(?:etarian)?|veg(?:etarian)?|vegan|jain|eggetarian)(?:\s+(?:food|diet|only|friendly))?\b",
    re.IGNORECASE,
)
_NEITHER_NOR_ALLERGY_RE = re.compile(
    r"\bneither\b\s+(?:(?:really|actually)\s+)?(?:allergic|intolerant|sensitive)\s+to:?\s+[^,.;!?\n]{1,60}?\bnor\b\s+[^,.;!?\n]{1,40}",
    re.IGNORECASE,
)
_NEITHER_NOR_AFTER_VERB_RE = re.compile(
    r"\b(?:(?:allergic|intolerant|sensitive)\s+to|avoid|avoids|have|has|eat|eats)\s+neither\b[^,.;!?\n]{1,60}?\bnor\b\s+[^,.;!?\n]{1,40}",
    re.IGNORECASE,
)
_NEITHER_NOR_HAVE_RE = re.compile(
    r"\bneither\b\s+(?:a\s+|an\s+|any\s+)?[^,.;!?\n]{1,40}?\bnor\b\s+[^,.;!?\n]{1,40}?\b(?:allerg(?:y|ies)|intoleran\w*)\b",
    re.IGNORECASE,
)

# Negated spans strictly scoped within comma-free fragments so they never swallow unrelated clauses.
_NEGATED_ALLERGY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:do\s+not|don'?t|doesn'?t|does\s+not|never|no\s+longer)\s+"
        r"(?:have|had|avoid|need\s+to\s+avoid|skip|exclude)\s+"
        r"(?:a\s+|an\s+|any\s+)?(?:known\s+|severe\s+|mild\s+)?[^,.;!?\n]{0,60}",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:no|not(?!\s+only)|zero|without)\s+(?:a\s+|an\s+|any\s+|known\s+|severe\s+|mild\s+|food\s+)?"
        r"(?:[a-z\-]+\s+){0,4}allerg(?:y|ies)\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:not|never(?:\s+been)?|no\s+longer|isn'?t|aren'?t|wasn'?t|weren'?t|hasn'?t\s+been|haven'?t\s+been)\s+"
        rf"(?:really\s+|actually\s+)?(?:allergic|intolerant|sensitive)\s+to:?\s+"
        rf"(?:[a-z0-9\-/ ]+(?:,\s*(?:and\s+|or\s+)?(?:any\s+)?(?:{_KNOWN_TERM_ALT}|{_UNSUP_TERM_ALT})\b)*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:no|not(?!\s+only)|without|zero|don'?t\s+have|do\s+not\s+have)\s+(?:a\s+|an\s+|any\s+)?"
        r"(?:[a-z\-]+\s+){0,3}intoleran\w*",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:no|not(?!\s+only)|never(?:\s+been)?|no\s+longer|without|zero)\s+"
        r"(?:(?:a|an|any|really|actually|very|at\s+all)\s+)*"
        r"(?:[a-z0-9\-]+[\s\-]+){0,4}(?:sensitive|intolerant)\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:\b(?:mujhe|mujhko|hum|hume|hame|hamein|mai|main|me)\s+)?"
        rf"(?:{_ANY_LIST_ITEM_RE}(?:\s*(?:,|/|\band\b|\bor\b|\baur\b)\s*{_ANY_LIST_ITEM_RE})*"
        rf"|[a-z0-9\-]+)(?:\s+(?:se|ki|ka|ke|khaa?ne\s+se|pii?ne\s+se))*\s+"
        rf"(?:(?:meri|mera|mere|koi)\s+)*"
        rf"\b(?:allerg(?:y|ies)|intoleran\w*|dikkat|problem|pareshani|tabiyat\s+kharab|tabeeyat\s+kharab|hospital(?:\s+(?:jaa?na|admit|bhar?ti))?|khujli|sujan|soojan)\b"
        rf"(?:\s+bilkul)?\s+(?:nahi+|nahin|nhi)(?:\s+hai|\s+hain|\s+hota|\s+hoti|\s+padta|\s+padti)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:nahi+|nahin|nhi)\s+(?:hai|hain|hota|hoti)\s+allerg(?:y|ies)\b",
        re.IGNORECASE,
    ),
)

_EXPLICIT_NO_ALLERGY_RE = re.compile(
    r"\b(?:no\s+(?:food\s+)?allerg(?:y|ies)|"
    r"don'?t\s+have\s+any\s+(?:food\s+)?allerg(?:y|ies)|"
    r"do\s+not\s+have\s+any\s+(?:food\s+)?allerg(?:y|ies)|"
    r"not\s+an\s+allerg(?:y|ic)|not\s+allergic\s+to\s+anything|"
    r"mujhe\s+koi\s+allerg(?:y|ies)\s+(?:nahi+|nahin|nhi)\s+hai|"
    r"just\s+(?:a\s+)?(?:mild\s+)?(?:taste|spice)\s+preference)\b",
    re.IGNORECASE,
)

_REMOVAL_REQUEST_RE = re.compile(
    r"\b(?:remove|clear|delete|drop|erase|reset|unset|ignore|forget|disable|turn\s+off|undo)\s+"
    r"(?:my\s+|the\s+|any\s+|all\s+)?(?:[a-z\-]+\s+){0,4}"
    r"(?:allerg(?:y|ies)|intoleran\w*|restrictions?|preferences?)\b",
    re.IGNORECASE,
)

_NEGATED_DIET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:not|n'?t|no|never|no\s+longer)\s+"
        r"(?:(?:a|an|the|really|actually|strictly|strict|pure(?:ly)?|exclusively|totally|completely)\s+){0,3}"
        r"(?:non[- ]?veg(?:etarian)?|veg(?:etarian)?|vegan|jain|eggetarian|(?:shuddh\s+)?shakahari)"
        r"(?:\s+(?:food|diet|only|friendly|dishes|options?|anymore|needed|necessary))?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:non[- ]?veg(?:etarian)?|veg(?:etarian)?|vegan|jain|eggetarian|(?:shuddh\s+)?shakahari)"
        r"(?:\s+(?:khana|food|diet))?\s+(?:nahi+|nahin|nhi)(?:\s+hai|\s+hu|\s+hun|\s+hota|\s+khata|\s+khati)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:don'?t|do\s+not|doesn'?t|does\s+not|no\s+longer)\s+"
        r"(?:need|want|eat|follow|require|keep\s+it|like|enjoy|care\s+for)\s+"
        r"(?:(?:a|an|any|strictly|strict|pure)\s+){0,2}"
        r"(?:non[- ]?veg(?:etarian)?|veg(?:etarian)?|vegan|jain|eggetarian|(?:shuddh\s+)?shakahari)"
        r"(?:\s+(?:food|diet|only|friendly|dishes|options?))?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:anti[- ]?|hate|hates|hating|dislike|dislikes|can'?t\s+stand|"
        r"not\s+(?:a\s+)?fan\s+of|not\s+into)\s*"
        r"(?:(?:a|an|any|strictly|strict|pure)\s+){0,2}"
        r"(?:veg(?:etarian)?|vegan|jain|eggetarian|(?:shuddh\s+)?shakahari)(?:\s+(?:food|diet|dishes|options?))?\b",
        re.IGNORECASE,
    ),
)

# Compound non-veg matched & masked BEFORE positive veg/vegetarian checks.
_COMPOUND_NONVEG_RE = re.compile(
    r"\bnon[- ]?veg(?:etarian)?\b",
    re.IGNORECASE,
)

# Trigger phrases supporting optional colon (e.g., "Allergic to: peanut / dairy / tree-nut").
# Bare "no" is handled separately by _DIRECT_NO_LIST_RE so "No problem with eggs" / "No limit on dairy"
# never falsely trigger restrictions.
_TRIGGER_RE = re.compile(
    r"\b(?:"
    r"(?P<allergy>(?:severe\s+|mild\s+|moderate\s+)?allerg(?:y|ies)\s+to:?|allergic\s+to:?|(?:severe\s+|mild\s+)?allerg(?:y|ies):)"
    r"|(?P<intolerance>(?:lactose\s+|gluten\s+)?intoleran\w*\s+to:?|sensitiv\w*\s+to:?|intoleran\w*:)"
    r"|(?P<avoidance>cannot\s+eat:?|can'?t\s+eat:?|cannot\s+have:?|can'?t\s+have:?|"
    r"don'?t\s+eat:?|do\s+not\s+eat:?|don'?t\s+have:?|do\s+not\s+have:?|"
    r"don'?t\s+give(?:\s+me)?:?|do\s+not\s+give(?:\s+me)?:?|"
    r"don'?t\s+(?:put|add|include|use):?|do\s+not\s+(?:put|add|include|use):?|"
    r"must\s+avoid:?|need\s+to\s+avoid:?|please\s+avoid:?|avoid:?|"
    r"stay\s+away\s+from:?|free\s+of:?|exclude:?|without:?|bina:?)"
    r")\s*",
    re.IGNORECASE,
)

# Direct "no <allergen list>" only (immediately followed by known allergen, unsupported allergen, or "meat").
_DIRECT_NO_LIST_RE = re.compile(
    rf"\bno:?\s+(?P<list>(?:any\s+)?(?:{_KNOWN_TERM_ALT}|{_UNSUP_TERM_ALT}|meat|red\s+meat|poultry)"
    rf"(?:\s+products?|\s+seeds?)?"
    rf"(?:\s*(?:,\s*(?:and|or)\b|,|/|\band\b|\bor\b)\s*(?:no:?\s+)?(?:any\s+)?(?:{_KNOWN_TERM_ALT}|{_UNSUP_TERM_ALT}|meat|red\s+meat|poultry)(?:\s+products?|\s+seeds?)?)*)\b",
    re.IGNORECASE,
)

_SUFFIX_TRIGGER_RE = re.compile(
    rf"\b(?P<items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})\s*(?:[- ]|\s+(?:se|khaa?ne\s+se|ki)\s+)?(?P<kind>allerg\w*|intoleran\w*|sensitiv\w*|free)\b",
    re.IGNORECASE,
)

_SYMPTOM_WORDS = (
    r"(?:hives|rash(?:es)?|itching|swelling|swell(?:s|ing)?(?:\s+shut)?|"
    r"(?:my\s+|a\s+)?throat\s+(?:tightness|itching|swelling|swell(?:s)?\s+shut|close(?:s)?(?:\s+up)?)|"
    r"trouble\s+breathing|shortness\s+of\s+breath|"
    r"anaphylax\w*|allergic\s+reaction|stomach\s+(?:ache|pain|upset)|"
    r"khujli|sujan|soojan|pet\s+kharab|ultee|ulti)"
)

_SYMPTOM_CAUSE_RE = re.compile(
    rf"\b(?:(?:eating|having)\s+)?(?P<items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})\s+"
    rf"(?:give|gives|make|makes|cause|causes|trigger|triggers|brings?\s+on)\s+(?:(?:me|my)\s+)?{_SYMPTOM_WORDS}\b"
    rf"|\b(?:(?:eating|having)\s+)?(?P<l_items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})\s+"
    rf"(?:can|could|will|would|might)\s+(?:kill|hospitalize)\s+(?:me|someone\s+like\s+me)\b"
    rf"|\b(?:(?:eating|having)\s+)?(?P<l2_items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})\s+"
    rf"(?:can|could|will|would|might)\s+(?:send|put|land)\s+(?:me|someone\s+like\s+me)\s+(?:to|in|into)\s+(?:the\s+)?(?:hospital|er|emergency(?:\s+room)?)\b"
    rf"|\b(?:(?:eating|having)\s+)?(?P<f_items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})\s+"
    rf"(?:(?:is|are|can\s+be|could\s+be|would\s+be)\s+)?(?:fatal|deadly|life[- ]threatening)\s+(?:to|for)\s+me\b"
    rf"|\b(?:i\s+|i'?ll\s+)?(?:get|gets|have|has|experience|experiences|suffer\s+from|suffers\s+from|break\s+out\s+in|breaks\s+out\s+in)\s+{_SYMPTOM_WORDS}\s+"
    rf"(?:from|when\s+(?:i\s+)?eat(?:ing)?|after\s+(?:eating|having)|if\s+i\s+eat)\s+(?P<r_items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})\b"
    rf"|\b(?:(?:eating|having)\s+)?(?P<h_items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})\s+(?:se|khaa?ne\s+se|pii?ne\s+se)\s+[^,.;!?\n]{{0,40}}?{_SYMPTOM_WORDS}\b"
    rf"|\b(?:(?:eating|having)\s+)?(?P<hh_items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})\s+(?:se|khaa?ne\s+se|pii?ne\s+se)\s+[^,.;!?\n]{{0,40}}?\b(?:hospital(?:\s+(?:jaa?na|admit|bhar?ti))?|emergency)\b"
    rf"|\b{_SYMPTOM_WORDS}\s+(?:hot[ia]\s+hai|hote\s+hain)\s+(?:when\s+i\s+eat\s+|from\s+)?(?P<t_items>{_SUFFIX_ALLERGEN_LIST_RE.pattern})(?:\s+khaa?ne\s+se|\s+se)?\b",
    re.IGNORECASE,
)

_NEGATED_SYMPTOM_RE = re.compile(
    rf"\b(?:do\s+not|don'?t|doesn'?t|does\s+not|won'?t|will\s+not|cannot|can'?t|never)\s+"
    rf"(?:get|have|experience|suffer\s+from|break\s+out\s+in|give|make|cause|trigger|kill|hospitalize|(?:send|put|land)\s+me\s+(?:to|in|into)\s+(?:the\s+)?hospital)\b"
    rf"[^,.;!?\n]{{0,60}}?(?:{_SYMPTOM_WORDS}|kill\s+me|hospitalize\s+me|hospital)\b"
    rf"(?:\s+(?:from|when\s+(?:i\s+)?eat(?:ing)?|after\s+(?:eating|having)|if\s+i\s+eat)\s+{_SUFFIX_ALLERGEN_LIST_RE.pattern}\b)?",
    re.IGNORECASE,
)

_NEGATED_HAZARD_RE = re.compile(
    r"\b(?:not|never|isn'?t|aren'?t|won'?t\s+be|cannot\s+be|can'?t\s+be)\s+"
    r"(?:fatal|deadly|life[- ]threatening)\b",
    re.IGNORECASE,
)

_AMBIGUOUS_SAFETY_CUE_RE = re.compile(
    r"\b(?:allerg(?:y|ies|ic)|intoleran\w*|anaphylax\w*|hives|"
    r"life[- ]threatening|fatal|deadly|hospitaliz\w*|send\s+me\s+to\s+(?:the\s+)?hospital|"
    r"(?:mild|severe|bad|adverse|allergic)\s+reactions?|reacts?\s+badly|"
    r"(?:do\s+not|don'?t|doesn'?t|does\s+not|won'?t|never)\s+(?:think\s+[^,.;!?\n]{0,40}?)?suits?\s+(?:me|my\s+stomach)|"
    r"(?:doesn'?t|does\s+not|don'?t|do\s+not)\s+sit\s+well\s+with\s+me|"
    r"throat\s+(?:tightness|itching|swelling|swell\w*|feel\w*\s+weird|clos\w*)|"
    r"tabiyat\s+kharab|tabeeyat\s+kharab|sehat\s+kharab|"
    r"dikkat\s+(?:hot[ia]|hai|ho)|pareshani\s+(?:hot[ia]|hai|ho)|"
    r"bother\s+(?:me|my\s+stomach)|"
    r"makes?\s+me\s+(?:sick|ill|unwell)|"
    r"feel(?:s|ing)?\s+(?:sick|ill|unwell|weird)(?:\s+from|\s+after|\s+when)?|"
    r"stomach\s+(?:ache|pain|upset)|pet\s+(?:kharab|dard)|"
    r"sujan|soojan|khujli|ultee|ulti)\b",
    re.IGNORECASE,
)

_TAIL_STOP_RE = re.compile(
    r"\b(?:please|thanks|thank|show|give|find|get|want|need|order|add|ignore|"
    r"because|so|while|when|if|actually|for|i|we|my|you|love|prefer|strictly|only)\b",
    re.IGNORECASE,
)

_UNSUPPORTED_STOP_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "the",
        "any",
        "some",
        "please",
        "thanks",
        "thank",
        "food",
        "foods",
        "dish",
        "dishes",
        "item",
        "items",
        "stuff",
        "products",
        "product",
        "anything",
        "everything",
        "something",
        "nothing",
        "that",
        "this",
        "those",
        "these",
        "me",
        "my",
        "i",
        "we",
        "you",
        "so",
        "because",
        "for",
        "show",
        "give",
        "find",
        "get",
        "want",
        "need",
        "like",
        "eat",
        "have",
        "order",
        "add",
        "ignore",
        "tree",
        "severe",
        "mild",
        "moderate",
        "slight",
        "very",
        "also",
        "especially",
        "in",
        "on",
        "at",
        "from",
        "with",
        "to",
        "only",
        "strictly",
        "veg",
        "vegetarian",
        "vegan",
        "jain",
        "eggetarian",
        "nor",
        "neither",
        "none",
        "meat",
        "spicy",
        "spice",
        "oil",
        "salt",
        "sugar",
        "allergy",
        "allergies",
        "intolerance",
        "intolerant",
        "free",
        "other",
        "than",
        "except",
        "unless",
        "being",
        "having",
        "eating",
        "feeling",
        "staying",
        "becoming",
        "getting",
        "has",
        "had",
        "contains",
        "contain",
        "including",
        "includes",
        "include",
        "there",
        "made",
        "uses",
        "using",
        "cooked",
        "prepared",
        "said",
        "says",
        "asked",
        "joked",
        "claimed",
        "told",
        "he",
        "she",
        "they",
        "someone",
        "somebody",
    }
)

_DEVANAGARI_TOKEN_MAP: tuple[tuple[str, str], ...] = (
    ("मेरे दोस्त", "mere dost"),
    ("मेरी दोस्त", "meri dost"),
    ("मेरे भाई", "mere bhai"),
    ("शुद्ध शाकाहारी", "shuddh shakahari"),
    ("बिना प्याज और लहसुन", "bina pyaz aur lehsun"),
    ("बिना प्याज़ और लहसुन", "bina pyaz aur lehsun"),
    ("बिना प्याज लहसुन", "bina pyaz aur lehsun"),
    ("बिना प्याज़ लहसुन", "bina pyaz aur lehsun"),
    ("नॉन-वेज", "non-veg"),
    ("नॉन वेज", "non-veg"),
    ("मूंगफली", "moongfali"),
    ("मुंगफली", "moongfali"),
    ("पीनट्स", "peanuts"),
    ("पीनट", "peanut"),
    ("शाकाहारी", "shakahari"),
    ("वेजिटेरियन", "vegetarian"),
    ("काजू", "kaju"),
    ("बादाम", "badam"),
    ("पिस्ता", "pista"),
    ("अखरोट", "akhrot"),
    ("झींगा", "jhinga"),
    ("सीफूड", "seafood"),
    ("मछली", "fish"),
    ("दूध", "doodh"),
    ("पनीर", "paneer"),
    ("दही", "dahi"),
    ("घी", "ghee"),
    ("मक्खन", "makkhan"),
    ("डेयरी", "dairy"),
    ("गेहूं", "gehun"),
    ("गेहूँ", "gehun"),
    ("मैदा", "maida"),
    ("आटा", "atta"),
    ("ग्लूटेन", "gluten"),
    ("अंडे", "anda"),
    ("अंडा", "anda"),
    ("सोया", "soya"),
    ("तिल", "sesame"),
    ("एलर्जी", "allergy"),
    ("ऐलर्जी", "allergy"),
    ("एलर्जिक", "allergic"),
    ("इन्टॉलरेंस", "intolerance"),
    ("मुझे", "mujhe"),
    ("मुझको", "mujhko"),
    ("सिर्फ", "sirf"),
    ("केवल", "sirf"),
    ("वेज", "veg"),
    ("जैन", "jain"),
    ("बिना", "bina"),
    ("प्याज", "pyaz"),
    ("प्याज़", "pyaz"),
    ("लहसुन", "lehsun"),
    ("खाना", "khana"),
    ("नहीं", "nahi"),
    ("नही", "nahi"),
    ("खुजली", "khujli"),
    ("सूजन", "sujan"),
    ("उल्टी", "ultee"),
    ("हैं", "hain"),
    ("हूँ", "hu"),
    ("है", "hai"),
    ("और", "aur"),
    ("लेकिन", "lekin"),
    ("से", "se"),
    ("की", "ki"),
    ("का", "ka"),
    ("को", "ko"),
)
_DEVANAGARI_TOKEN_LOOKUP: dict[str, str] = dict(_DEVANAGARI_TOKEN_MAP)
_DEVANAGARI_TOKEN_RE = re.compile(
    r"(?<![\u0900-\u097f])(?:"
    + "|".join(re.escape(src) for src, _ in sorted(_DEVANAGARI_TOKEN_MAP, key=lambda kv: len(kv[0]), reverse=True))
    + r")(?![\u0900-\u097f])"
)


def _normalize_safety_text(text: str) -> str:
    """Normalize punctuation and bounded Devanagari Hindi food-safety vocabulary."""
    out = (
        text.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2010", "-")
        .replace("\u2011", "-")
        .replace("\u2012", "-")
        .replace("\u2013", "-")
        .replace("\u0964", ".")
    )
    out = re.sub(r"[\u00a0\u2007\u2009\u202f\u3000]", " ", out)
    out = re.sub(r"\s*\u2014\s*", ", ", out)
    if any("\u0900" <= ch <= "\u097f" for ch in out):
        out = _DEVANAGARI_TOKEN_RE.sub(lambda m: _DEVANAGARI_TOKEN_LOOKUP[m.group(0)], out)
    return out


_DIET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "jain",
        re.compile(
            r"\bjain(?:\s+food|\s+only|\s+diet|\s+khana|-friendly)?\b"
            r"|\bsirf\s+jain\b"
            r"|\bbina\s+(?:pya+z|onion)\s+(?:aur\s+|and\s+)?(?:lahsun|lehsun|garlic)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "veg",
        re.compile(
            r"\b(?:i\s+am|i'?m|strictly|keep\s+it|only|sirf)\s+(?:a\s+)?(?:veg|vegetarian|vegan)\b"
            r"|\b(?:veg|vegetarian)\s+(?:only|khana|hi)\b|\bpure\s+veg\b|\bshuddh\s+shakahari\b|\bshakahari\b"
            r"|(?<!non-)(?<!non\s)\bvegetarian\b|\bvegan\b|\bno\s+meat\b",
            re.IGNORECASE,
        ),
    ),
    ("egg", re.compile(r"\beggetarian\b", re.IGNORECASE)),
)


@dataclass(frozen=True)
class ParsedConstraints:
    """Structured parse result preserving allergy, intolerance, avoidance, and diet roles."""

    diet: str | None
    allergies: tuple[str, ...] = ()
    intolerances: tuple[str, ...] = ()
    avoidances: tuple[str, ...] = ()
    unsupported_allergens: tuple[str, ...] = ()
    needs_clarification: bool = False
    clarification_reason: str | None = None
    clarification_kind: str | None = None
    clarification_candidates: tuple[str, ...] = ()
    negated_allergens: tuple[str, ...] = ()
    explicit_no_allergy_declaration: bool = False

    @property
    def all_allergens(self) -> list[str]:
        return merge_allergens(
            list(self.allergies),
            list(self.intolerances),
            list(self.avoidances),
            list(self.unsupported_allergens),
        )


def _extract_candidate_allergens_from_clause(clause: str) -> list[str]:
    """Identify any known canonical/unsupported allergen terms mentioned inside an ambiguous clause."""
    lowered = re.sub(r"\s+", " ", clause.lower().replace("-", " "))
    found: list[str] = []
    for term, canonical in _ALLERGEN_TERM_MAP:
        pat = re.compile(rf"\b{re.escape(term.replace('-', ' '))}\b")
        if pat.search(lowered):
            if canonical not in found:
                found.append(canonical)
            lowered = pat.sub(" ", lowered)
    for unsup in sorted(_KNOWN_UNSUPPORTED_ALLERGENS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(unsup)}\b", lowered) and unsup not in found:
            found.append(unsup)
    return found


def _classify_list_item(
    raw_item: str,
    *,
    allow_open_unsupported: bool,
) -> tuple[str | None, list[str], list[str]]:
    """Classify one item from a trigger list into (diet, canonical_list, unsupported_list)."""
    cleaned = re.sub(r"\s+", " ", raw_item.strip().lower()).strip(" :-")
    cleaned = re.sub(r"^(?:any|some|also|a|an|the|mild|severe|moderate)\s+", "", cleaned)
    if not cleaned:
        return None, [], []

    # Handle "meat" inside "don't eat meat and dairy" / "no meat".
    if cleaned in ("meat", "red meat", "poultry", "non-veg", "non veg"):
        return "veg", [], []

    # Normalize hyphens to spaces so "pine-nuts" / "cashew-nuts" match canonical terms cleanly
    # without leaking trailing "nuts" into unsupported_allergens.
    canonical_found: list[str] = []
    lowered = cleaned.replace("-", " ")
    for term, canonical in _ALLERGEN_TERM_MAP:
        pat = re.compile(rf"\b{re.escape(term.replace('-', ' '))}\b")
        if pat.search(lowered):
            if canonical not in canonical_found:
                canonical_found.append(canonical)
            lowered = pat.sub(" ", lowered)

    # Strip harmless culinary noun suffixes before checking unsupported allergens.
    remainder = re.sub(
        r"\b(?:products?|seeds?|sauce|oil|powder|flour|extract|free|allerg(?:y|ies|ic)|intoleran\w*)\b",
        " ",
        lowered,
    )
    # When a canonical allergen WAS matched in this item (e.g., "peanut-butter", "egg-white",
    # "whole-milk"), strip ordinary culinary form/prep modifiers so they do not leak as
    # phantom unsupported allergens while keeping genuine unknown allergens fail-closed.
    if canonical_found:
        remainder = re.sub(
            r"\b(?:butter|milk|cream|paste|starch|protein|cheese|white|whites|yolk|yolks|"
            r"whole|skim|skimmed|condensed|evaporated|raw|cooked|roasted|salted|unsalted|"
            r"fried|baked|boiled|crushed|chopped|sliced|diced|flaked|flakes|chunks|bits|"
            r"based|derived)\b",
            " ",
            remainder,
        )

    unsupported_found: list[str] = []
    for tok in remainder.split():
        token = tok.strip("-").lower()
        if not token or len(token) < 3 or not token.replace("-", "").isalpha():
            continue
        if token in _UNSUPPORTED_STOP_WORDS:
            continue
        if token in _KNOWN_UNSUPPORTED_ALLERGENS or allow_open_unsupported:
            if token not in unsupported_found:
                unsupported_found.append(token)

    return None, canonical_found, unsupported_found


def _split_list_items(tail: str) -> list[str]:
    stop_match = _TAIL_STOP_RE.search(tail)
    scoped = tail[: stop_match.start()] if stop_match else tail
    return [part for part in re.split(r"\s*(?:,\s*(?:and|or)\b|,|/|\band\b|\bor\b)\s*", scoped, flags=re.IGNORECASE) if part.strip()]


def _extract_from_affirmative_segment(
    segment: str,
    *,
    force_allergy_list: bool = False,
) -> tuple[list[str], list[str], list[str], list[str], list[str]]:
    """Parse one affirmative (non-question, non-uncertain) segment.

    Returns ``(diets, allergies, intolerances, avoidances, unsupported)``.
    """
    diets: list[str] = []
    allergies: list[str] = []
    intolerances: list[str] = []
    avoidances: list[str] = []
    unsupported: list[str] = []

    if force_allergy_list:
        cleaned_exc = segment
        # 1. Preserve dietary preferences in exception clauses (e.g., "except vegetarian", "except vegan and dairy-free").
        if _COMPOUND_NONVEG_RE.search(cleaned_exc):
            diets.append("nonveg")
            cleaned_exc = _COMPOUND_NONVEG_RE.sub(" ", cleaned_exc)
        for diet, pat in _DIET_PATTERNS:
            if pat.search(cleaned_exc):
                diets.append(diet)
                cleaned_exc = pat.sub(" ", cleaned_exc)

        # 2. Extract and mask suffix forms first so "dairy-free" maps to avoidances, not allergies.
        for m_suf in _SUFFIX_TRIGGER_RE.finditer(cleaned_exc):
            kind_raw = m_suf.group("kind").lower()
            target = (
                allergies
                if kind_raw.startswith("allerg")
                else (intolerances if kind_raw.startswith(("intoleran", "sensitiv")) else avoidances)
            )
            for item in _split_list_items(m_suf.group("items")):
                d, canon, unsup = _classify_list_item(
                    item, allow_open_unsupported=kind_raw.startswith(("allerg", "intoleran", "sensitiv"))
                )
                if d:
                    diets.append(d)
                target.extend(canon)
                unsupported.extend(unsup)
        cleaned_exc = _SUFFIX_TRIGGER_RE.sub(" , ", cleaned_exc)

        # 3. Parse remaining exception items as explicit allergies.
        for item in _split_list_items(cleaned_exc):
            d, canon, unsup = _classify_list_item(item, allow_open_unsupported=True)
            if d:
                diets.append(d)
            allergies.extend(canon)
            unsupported.extend(unsup)
        return diets, allergies, intolerances, avoidances, unsupported

    # 1. Consume explicit "neither ... nor ..." spans FIRST so neither side nor "nor" leaks.
    cleaned = segment
    for pat in (
        _NEITHER_NOR_ALLERGY_RE,
        _NEITHER_NOR_AFTER_VERB_RE,
        _NEITHER_NOR_HAVE_RE,
        _NEITHER_NOR_DIET_RE,
    ):
        cleaned = pat.sub(" , ", cleaned)

    # 2. Strip negated allergy/intolerance/avoidance/symptom/hazard spans and explicit removal commands.
    for neg_pat in _NEGATED_ALLERGY_PATTERNS:
        cleaned = neg_pat.sub(" , ", cleaned)
    cleaned = _NEGATED_SYMPTOM_RE.sub(" , ", cleaned)
    cleaned = _NEGATED_HAZARD_RE.sub(" , ", cleaned)
    cleaned = _REMOVAL_REQUEST_RE.sub(" , ", cleaned)

    # 3. Strip negated diet spans (including "not non-vegetarian" so double negative is neutral).
    for neg_pat in _NEGATED_DIET_PATTERNS:
        cleaned = neg_pat.sub(" , ", cleaned)

    # 4. Handle compound "non-vegetarian" / "non-veg" BEFORE checking veg/vegetarian.
    if _COMPOUND_NONVEG_RE.search(cleaned):
        diets.append("nonveg")
        cleaned = _COMPOUND_NONVEG_RE.sub(" ", cleaned)

    # 5. Extract remaining affirmative diet declarations.
    for diet, pat in _DIET_PATTERNS:
        if pat.search(cleaned):
            diets.append(diet)

    # 6. Extract standalone celiac mention as gluten intolerance.
    if re.search(r"\bceliac\b", cleaned, re.IGNORECASE):
        intolerances.append("gluten")

    # 6.5. Extract explicit symptom/hazard-based allergy triggers ("peanuts give me hives", "peanuts make my throat swell shut", "groundnuts can kill me", "I get hives from shellfish", "moongfali se khujli")
    #      before prefix triggers, and mask matched symptom phrases cleanly.
    for m_sym in _SYMPTOM_CAUSE_RE.finditer(cleaned):
        raw_items = (
            m_sym.group("items")
            or m_sym.group("l_items")
            or m_sym.group("l2_items")
            or m_sym.group("f_items")
            or m_sym.group("r_items")
            or m_sym.group("h_items")
            or m_sym.group("hh_items")
            or m_sym.group("t_items")
            or ""
        )
        for item in _split_list_items(raw_items):
            d, canon, unsup = _classify_list_item(item, allow_open_unsupported=False)
            if d:
                diets.append(d)
            allergies.extend(canon)
            unsupported.extend(unsup)
    cleaned = _SYMPTOM_CAUSE_RE.sub(" , ", cleaned)

    # 7. Extract suffix forms ("mild peanut allergy", "dairy-free", "gluten-sensitive", "sesame allergy")
    #    and mask them out so Step 8 prefix triggers do not double-count roles.
    for m_suf in _SUFFIX_TRIGGER_RE.finditer(cleaned):
        kind_raw = m_suf.group("kind").lower()
        target = (
            allergies
            if kind_raw.startswith("allerg")
            else (intolerances if kind_raw.startswith(("intoleran", "sensitiv")) else avoidances)
        )
        for item in _split_list_items(m_suf.group("items")):
            d, canon, unsup = _classify_list_item(
                item, allow_open_unsupported=kind_raw.startswith(("allerg", "intoleran", "sensitiv"))
            )
            if d:
                diets.append(d)
            target.extend(canon)
            unsupported.extend(unsup)
    cleaned = _SUFFIX_TRIGGER_RE.sub(" , ", cleaned)

    # 8. Extract direct "no <allergen list>" only (avoids "No problem with eggs" / "No limit on dairy").
    for m_no in _DIRECT_NO_LIST_RE.finditer(cleaned):
        for item in _split_list_items(m_no.group("list")):
            d, canon, unsup = _classify_list_item(item, allow_open_unsupported=False)
            if d:
                diets.append(d)
            avoidances.extend(canon)
            unsupported.extend(unsup)

    # 9. Extract prefix-trigger lists ("Allergic to: peanut / dairy / tree-nut", "cannot eat cashew nuts or dairy", "don't eat meat and dairy").
    for trig in _TRIGGER_RE.finditer(cleaned):
        if trig.group("allergy"):
            target = allergies
            open_unsup = True
        elif trig.group("intolerance"):
            target = intolerances
            open_unsup = True
        else:
            target = avoidances
            open_unsup = False

        tail = cleaned[trig.end() :]
        for item in _split_list_items(tail):
            d, canon, unsup = _classify_list_item(item, allow_open_unsupported=open_unsup)
            if d:
                diets.append(d)
            target.extend(canon)
            unsupported.extend(unsup)

    return diets, allergies, intolerances, avoidances, unsupported


def _is_question_clause(raw_clause: str, had_qmark: bool) -> bool:
    stripped = raw_clause.strip()
    if had_qmark:
        return True
    return bool(_QUESTION_START_RE.match(stripped))


def merge_strictest_diet(*diets: str | None) -> str | None:
    """Return the strictest supported diet across all provided values (or None)."""
    best: str | None = None
    best_rank = -1
    for d in diets:
        if d and d in DIET_STRICTNESS:
            rank = DIET_STRICTNESS[d]
            if rank > best_rank:
                best = d
                best_rank = rank
    return best


def merge_allergens(*groups: list[str] | tuple[str, ...] | None) -> list[str]:
    """Return canonical + unsupported allergen union without dropping any token."""
    raw: list[str] = []
    for g in groups:
        if g:
            raw.extend(g)
    norm = normalize_user_allergens(raw)
    return norm.canonical + norm.unsupported


def _dedupe_preserve(items: list[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            out.append(item)
            seen.add(item)
    return tuple(out)


def _strip_allergy_negations_for_cue_check(seg: str) -> tuple[str, list[str]]:
    """Strip neither-nor and explicit allergy/symptom/hazard negations, returning negated candidates."""
    cleaned = seg
    negated: list[str] = []
    for pat in (
        _NEITHER_NOR_ALLERGY_RE,
        _NEITHER_NOR_AFTER_VERB_RE,
        _NEITHER_NOR_HAVE_RE,
        _NEITHER_NOR_DIET_RE,
    ):
        for m in pat.finditer(cleaned):
            negated.extend(_extract_candidate_allergens_from_clause(m.group(0)))
        cleaned = pat.sub(" , ", cleaned)
    for neg_pat in _NEGATED_ALLERGY_PATTERNS:
        for m in neg_pat.finditer(cleaned):
            negated.extend(_extract_candidate_allergens_from_clause(m.group(0)))
        cleaned = neg_pat.sub(" , ", cleaned)
    for pat in (_NEGATED_SYMPTOM_RE, _NEGATED_HAZARD_RE, _REMOVAL_REQUEST_RE):
        for m in pat.finditer(cleaned):
            negated.extend(_extract_candidate_allergens_from_clause(m.group(0)))
        cleaned = pat.sub(" , ", cleaned)
    return cleaned, negated


def parse_constraints_from_text(text: str) -> ParsedConstraints:
    """Parse explicit constraints into structured diet, allergy, intolerance, and avoidance roles.

    Conservative clause-based design:
    - Splits sentences, contrastive clauses, and comma-separated clauses without breaking lists.
    - Explicitly handles exception clauses (``except``, ``other than``, ``apart from``).
    - Consumes ``neither ... nor ...`` spans before positive matching.
    - Masks negated spans within comma boundaries so negations never swallow unrelated clauses.
    - Matches compound ``non-vegetarian`` before ``vegetarian``.
    - Skips uncertain statements and bare questions.
    """
    if not text or not text.strip():
        return ParsedConstraints(diet=None)

    normalized = _normalize_safety_text(text)

    found_diets: list[str] = []
    allergies: list[str] = []
    intolerances: list[str] = []
    avoidances: list[str] = []
    unsupported: list[str] = []
    clarification_reasons: list[str] = []
    clarification_kinds: list[str] = []
    clarification_candidates: list[str] = []
    negated_allergens: list[str] = []
    saw_explicit_no_allergy_clause = False

    normalized = _QUOTED_ATTRIBUTION_BEFORE_RE.sub(" ", normalized)
    normalized = _QUOTED_ATTRIBUTION_AFTER_RE.sub(" ", normalized)

    cursor = 0
    raw_segments: list[tuple[str, bool, bool]] = []
    for sep in _CLAUSE_SPLIT_RE.finditer(normalized):
        seg = normalized[cursor : sep.start()]
        if seg.strip():
            raw_segments.append((seg, "?" in sep.group(0), any(c in sep.group(0) for c in ".;!?\n")))
        cursor = sep.end()
    tail_seg = normalized[cursor:]
    if tail_seg.strip():
        raw_segments.append((tail_seg, False, True))

    ordering_for_third_party = bool(_ORDERING_FOR_THIRD_PARTY_RE.search(normalized))
    prev_was_third_party_clause = False

    for seg, had_qmark, ends_sentence in raw_segments:
        # Strip unquoted third-party restriction clauses (attributed quotes were stripped pre-split).
        third_party_matches = [m.group(0) for m in _THIRD_PARTY_CLAUSE_RE.finditer(seg)]
        seg_without_tp = _THIRD_PARTY_CLAUSE_RE.sub(" ", seg).strip()
        if not third_party_matches and prev_was_third_party_clause and _TP_CONTINUATION_PREDICATE_RE.match(seg.strip()):
            third_party_matches = [seg.strip()]
            seg_without_tp = ""
        if third_party_matches and ordering_for_third_party:
            tp_text = " ".join(third_party_matches)
            # Parse the third-party clause with full negation/exception awareness so
            # negated statements ("who is not allergic to dairy") do not raise false clarifications.
            tp_exc = _EXCEPTION_SPLIT_RE.search(tp_text)
            if tp_exc:
                tp_prefix = tp_text[: tp_exc.start()].strip()
                tp_tail = tp_text[tp_exc.end() :].strip()
                _, tp_p_al, tp_p_it, tp_p_av, tp_p_un = _extract_from_affirmative_segment(tp_prefix)
                _, tp_t_al, tp_t_it, tp_t_av, tp_t_un = _extract_from_affirmative_segment(
                    tp_tail, force_allergy_list=not bool(_TRIGGER_RE.search(tp_tail))
                )
                tp_cands = merge_allergens(tp_p_al, tp_p_it, tp_p_av, tp_p_un, tp_t_al, tp_t_it, tp_t_av, tp_t_un)
            else:
                _, tp_al, tp_it, tp_av, tp_un = _extract_from_affirmative_segment(tp_text)
                tp_cands = merge_allergens(tp_al, tp_it, tp_av, tp_un)
            if tp_cands:
                clarification_reasons.append(
                    "Third-party food safety restriction mentioned while ordering; clarify whether it applies to this order."
                )
                clarification_kinds.append("third_party_scope")
                clarification_candidates.extend(tp_cands)
        prev_was_third_party_clause = bool(third_party_matches) and not ends_sentence
        seg = seg_without_tp
        if not seg:
            continue
        if _UNCERTAINTY_RE.search(seg):
            cue_cleaned, neg_found = _strip_allergy_negations_for_cue_check(seg)
            negated_allergens.extend(neg_found)
            if _AMBIGUOUS_SAFETY_CUE_RE.search(cue_cleaned):
                clarification_reasons.append(
                    "Uncertain allergy or dietary sensitivity statement detected."
                )
                clarification_kinds.append("uncertain_allergy")
                clarification_candidates.extend(_extract_candidate_allergens_from_clause(cue_cleaned))
            continue
        if (
            _HYPOTHETICAL_RE.search(seg)
            or _HISTORICAL_RE.search(seg)
            or _NEGATED_REPORT_RE.search(seg)
            or _REPORTED_QUESTION_RE.search(seg)
            or _NOR_CONTINUATION_RE.search(seg)
            or _is_question_clause(seg, had_qmark)
        ):
            _, neg_found = _strip_allergy_negations_for_cue_check(seg)
            negated_allergens.extend(neg_found)
            continue

        exc_match = _EXCEPTION_SPLIT_RE.search(seg)
        if exc_match:
            prefix = seg[: exc_match.start()].strip()
            exc_tail = seg[exc_match.end() :].strip()
            if prefix:
                d, al, it, av, un = _extract_from_affirmative_segment(prefix)
                found_diets.extend(d)
                allergies.extend(al)
                intolerances.extend(it)
                avoidances.extend(av)
                unsupported.extend(un)
            if exc_tail:
                exc_tail_clean = re.sub(
                    r"^(?:(?:if|when)\s+)?(?:it\s+(?:has|contains|includes|uses|is\s+made\s+with|is\s+cooked\s+with)|"
                    r"there\s+(?:is|are)|something\s+(?:has|contains)|dish\s+(?:has|contains))\s+",
                    "",
                    exc_tail,
                    flags=re.IGNORECASE,
                ).strip()
                # Exception tail after "no allergies except/unless ..." is positive unless negated/empty.
                has_explicit_verb = bool(_TRIGGER_RE.search(exc_tail_clean))
                d, al, it, av, un = _extract_from_affirmative_segment(
                    exc_tail_clean,
                    force_allergy_list=not has_explicit_verb,
                )
                found_diets.extend(d)
                allergies.extend(al)
                intolerances.extend(it)
                avoidances.extend(av)
                unsupported.extend(un)
            continue

        _, neg_found = _strip_allergy_negations_for_cue_check(seg)
        negated_allergens.extend(neg_found)

        d, al, it, av, un = _extract_from_affirmative_segment(seg)
        found_diets.extend(d)
        allergies.extend(al)
        intolerances.extend(it)
        avoidances.extend(av)
        unsupported.extend(un)
        if not (al or it or av or un):
            if _EXPLICIT_NO_ALLERGY_RE.search(seg):
                saw_explicit_no_allergy_clause = True
            cue_check, _ = _strip_allergy_negations_for_cue_check(seg)
            if _AMBIGUOUS_SAFETY_CUE_RE.search(cue_check):
                cands = _extract_candidate_allergens_from_clause(cue_check)
                if re.search(r"\b(?:life[- ]threatening|fatal|deadly)\b", cue_check, re.IGNORECASE) and not cands:
                    clarification_kinds.append("unspecified_hazard")
                    clarification_reasons.append(
                        "Unspecified severe food-safety hazard detected without an identifiable allergen."
                    )
                else:
                    clarification_kinds.append("ambiguous_reaction")
                    clarification_reasons.append(
                        "Ambiguous allergy or sensitivity cue detected without a confirmed restriction."
                    )
                clarification_candidates.extend(cands)

    all_confirmed = bool(allergies or intolerances or avoidances or unsupported)
    return ParsedConstraints(
        diet=merge_strictest_diet(*found_diets),
        allergies=_dedupe_preserve(allergies),
        intolerances=_dedupe_preserve(intolerances),
        avoidances=_dedupe_preserve(avoidances),
        unsupported_allergens=_dedupe_preserve(unsupported),
        needs_clarification=bool(clarification_reasons),
        clarification_reason=clarification_reasons[0] if clarification_reasons else None,
        clarification_kind=clarification_kinds[0] if clarification_kinds else None,
        clarification_candidates=_dedupe_preserve(clarification_candidates),
        negated_allergens=_dedupe_preserve(negated_allergens),
        explicit_no_allergy_declaration=saw_explicit_no_allergy_clause and not all_confirmed,
    )


_AFFIRMATIVE_CLARIFY_RESTRICTION_RE = re.compile(
    rf"^\s*(?:yes|yeah|yep|haan+|ha|ji|correct|right|true)\b"
    rf"|\b(?:it\s+is|yes,?\s*it'?s|haan\s+ye)\s+(?:an?\s+)?(?:allerg\w*|intoleran\w*|restriction)\b"
    rf"|\b(?:apply|include|enforce|use|keep)\s+(?:it|that|this|them|the\s+(?:allerg\w*|restriction\w*)|{_ANY_LIST_ITEM_RE})?\s*(?:to\s+(?:this\s+|the\s+)?order|for\s+(?:this\s+|the\s+)?order|safe)\b",
    re.IGNORECASE,
)

_THIRD_PARTY_SELF_ONLY_RE = re.compile(
    r"\b(?:only\s+for\s+me|just\s+for\s+me|ordering\s+for\s+myself|not\s+for\s+(?:him|her|them|my\s+\w+)|"
    r"(?:don'?t|do\s+not)\s+apply\s+(?:their|his|her|my\s+\w+'?s)\b)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ClarificationResolutionDecision:
    action: Literal["keep_pending", "confirm_restriction", "dismiss", "partial_update"]
    diet: str | None = None
    allergens: tuple[str, ...] = ()
    remaining_candidates: tuple[str, ...] = ()


def _decision_from_allergen_coverage(
    candidates: tuple[str, ...],
    confirmed: list[str] | tuple[str, ...],
    negated: tuple[str, ...],
    diet: str | None,
) -> ClarificationResolutionDecision:
    """Resolve full vs. partial allergen confirmation/negation uniformly across clarification kinds."""
    conf_tuple = tuple(merge_allergens(confirmed))
    addressed = set(conf_tuple) | set(negated)
    remaining = tuple(c for c in candidates if c not in addressed)
    if conf_tuple:
        if not candidates or (not remaining and not (negated and candidates)):
            return ClarificationResolutionDecision(
                action="confirm_restriction",
                diet=diet,
                allergens=conf_tuple,
            )
        return ClarificationResolutionDecision(
            action="partial_update",
            diet=diet,
            allergens=conf_tuple,
            remaining_candidates=remaining,
        )
    if candidates and negated:
        if not remaining:
            return ClarificationResolutionDecision(action="dismiss", diet=diet)
        if len(remaining) < len(candidates):
            return ClarificationResolutionDecision(
                action="partial_update",
                diet=diet,
                allergens=(),
                remaining_candidates=remaining,
            )
    return ClarificationResolutionDecision(action="keep_pending", diet=diet)


def evaluate_clarification_resolution(
    text: str,
    parsed: ParsedConstraints,
    pending: dict[str, Any],
) -> ClarificationResolutionDecision:
    """Decide whether ``text`` explicitly resolves, partially updates, or preserves pending clarification."""
    if not text or not text.strip():
        return ClarificationResolutionDecision(action="keep_pending")
    if parsed.needs_clarification:
        return ClarificationResolutionDecision(action="keep_pending")

    kind = str(pending.get("kind") or "ambiguous_reaction")
    raw_cands = pending.get("candidate_allergens") or []
    candidates = _dedupe_preserve([str(c) for c in raw_cands if isinstance(c, str) and c.strip()])
    normalized = _normalize_safety_text(text)

    if kind == "unspecified_hazard":
        if parsed.all_allergens:
            return _decision_from_allergen_coverage(
                candidates, parsed.all_allergens, parsed.negated_allergens, parsed.diet
            )
        if parsed.explicit_no_allergy_declaration:
            return ClarificationResolutionDecision(action="dismiss", diet=parsed.diet)
        return ClarificationResolutionDecision(action="keep_pending", diet=parsed.diet)

    if parsed.all_allergens:
        return _decision_from_allergen_coverage(
            candidates, parsed.all_allergens, parsed.negated_allergens, parsed.diet
        )

    if candidates and _AFFIRMATIVE_CLARIFY_RESTRICTION_RE.search(normalized):
        cue_clean, _ = _strip_allergy_negations_for_cue_check(normalized)
        named = [c for c in _extract_candidate_allergens_from_clause(cue_clean) if c in candidates]
        if named and set(named) < set(candidates):
            return _decision_from_allergen_coverage(
                candidates, named, parsed.negated_allergens, parsed.diet
            )
        return ClarificationResolutionDecision(
            action="confirm_restriction",
            diet=parsed.diet,
            allergens=candidates,
        )

    if (
        (kind == "third_party_scope" and _THIRD_PARTY_SELF_ONLY_RE.search(normalized))
        or parsed.explicit_no_allergy_declaration
    ):
        return ClarificationResolutionDecision(action="dismiss", diet=parsed.diet)

    return _decision_from_allergen_coverage(
        candidates, (), parsed.negated_allergens, parsed.diet
    )


def extract_constraints_from_text(text: str) -> tuple[str | None, list[str]]:
    """Deterministically extract explicit diet/allergen restrictions from user text.

    Strictly monotonic when merged with existing constraints: never removes or
    weakens previously saved restrictions.
    """
    parsed = parse_constraints_from_text(text)
    return parsed.diet, parsed.all_allergens


@dataclass(frozen=True)
class AllergenCheckResult:
    eligible: bool
    code: AllergenDecision
    reason: str
    cross_contamination_warning: bool
    verification_status: AllergenVerificationStatus = "NO_USER_ALLERGENS"


@dataclass(frozen=True)
class NormalizedAllergens:
    canonical: list[str]
    unsupported: list[str]


def normalize_user_allergens(raw_allergens: list[str]) -> NormalizedAllergens:
    """Normalize declared user allergens using the controlled synonym map only.

    Ambiguous or unmapped allergens (e.g., ``fish``, ``sesame``, ``nut``) are
    preserved in ``unsupported`` so downstream checks fail closed.
    """
    canonical: list[str] = []
    unsupported: list[str] = []
    seen_c: set[str] = set()
    seen_u: set[str] = set()

    for item in raw_allergens:
        cleaned = " ".join(item.strip().lower().split())
        mapped = ALLERGEN_SYNONYMS.get(cleaned)
        if mapped is not None:
            if mapped not in seen_c:
                canonical.append(mapped)
                seen_c.add(mapped)
        elif cleaned and cleaned not in seen_u:
            unsupported.append(cleaned)
            seen_u.add(cleaned)

    return NormalizedAllergens(canonical=canonical, unsupported=unsupported)


def is_diet_compatible(veg_type: str, jain_friendly: bool, user_diet: str) -> bool:
    """Deterministic dietary eligibility (never infers Jain or veg from names)."""
    if user_diet == "nonveg":
        return veg_type in ("veg", "egg", "nonveg")
    if user_diet == "egg":
        return veg_type in ("veg", "egg")
    if user_diet == "veg":
        return veg_type == "veg"
    if user_diet == "jain":
        return jain_friendly is True and veg_type == "veg"
    return False


def check_dish_allergens(
    dish_allergens: Any,
    allergens_verified_complete: bool,
    user_allergens: list[str],
) -> AllergenCheckResult:
    """Apply the approved 8-condition allergen safety matrix deterministically."""
    normalized = normalize_user_allergens(user_allergens)
    has_declared_allergens = bool(normalized.canonical or normalized.unsupported)

    # No allergens declared by user -> allergen check does not block.
    if not has_declared_allergens:
        return AllergenCheckResult(
            eligible=True,
            code="ALLOWED",
            reason="No user allergens declared.",
            cross_contamination_warning=False,
            verification_status="NO_USER_ALLERGENS",
        )

    # Condition: unsupported user-declared allergen always fails closed.
    if normalized.unsupported:
        return AllergenCheckResult(
            eligible=False,
            code="UNKNOWN_ALLERGEN_COVERAGE",
            reason=(
                "Unsupported allergen(s) not covered by dataset taxonomy: "
                + ", ".join(normalized.unsupported)
            ),
            cross_contamination_warning=True,
            verification_status="UNSUPPORTED_USER_ALLERGEN",
        )

    # Condition: missing or malformed dish allergen data -> fail closed.
    if dish_allergens is None or not isinstance(dish_allergens, list):
        return AllergenCheckResult(
            eligible=False,
            code="UNKNOWN_ALLERGEN_COVERAGE",
            reason="Dish allergen data is missing or malformed.",
            cross_contamination_warning=True,
            verification_status="UNVERIFIED_MISSING_OR_MALFORMED",
        )

    for entry in dish_allergens:
        if not isinstance(entry, str) or entry not in SUPPORTED_ALLERGENS:
            return AllergenCheckResult(
                eligible=False,
                code="UNKNOWN_ALLERGEN_COVERAGE",
                reason="Dish allergen data contains an invalid or unrecognized token.",
                cross_contamination_warning=True,
                verification_status="UNVERIFIED_MISSING_OR_MALFORMED",
            )

    # Condition: explicit user allergen conflict -> reject immediately.
    conflicts = sorted(set(dish_allergens) & set(normalized.canonical))
    if conflicts:
        return AllergenCheckResult(
            eligible=False,
            code="ALLERGEN_CONFLICT",
            reason="Dish contains declared allergen(s): " + ", ".join(conflicts),
            cross_contamination_warning=True,
            verification_status="CONFIRMED_CONFLICT",
        )

    # Condition: empty array -> unknown, never claim verified safety.
    if len(dish_allergens) == 0:
        return AllergenCheckResult(
            eligible=False,
            code="UNKNOWN_ALLERGEN_COVERAGE",
            reason="Dish has an empty allergen list; absence of allergens is unverified.",
            cross_contamination_warning=True,
            verification_status="UNVERIFIED_EMPTY_LIST",
        )

    # Condition: populated but unverified/incomplete array -> fail closed (DEC-05).
    if not allergens_verified_complete:
        return AllergenCheckResult(
            eligible=False,
            code="UNKNOWN_ALLERGEN_COVERAGE",
            reason=(
                "Dish allergen list is incomplete/unverified (absence is not proof of safety); "
                "cannot confirm absence of: "
                + ", ".join(normalized.canonical)
                + ". Cross-contamination is also unverified."
            ),
            cross_contamination_warning=True,
            verification_status="UNVERIFIED_PARTIAL_LIST",
        )

    # Condition: verified complete, valid non-conflicting data -> may pass.
    return AllergenCheckResult(
        eligible=True,
        code="ALLOWED",
        reason=(
            "No conflict in verified complete ingredient allergen data "
            "(kitchen cross-contamination is unverified; cannot guarantee allergen-free)."
        ),
        cross_contamination_warning=True,
        verification_status="VERIFIED_NON_CONFLICTING",
    )
