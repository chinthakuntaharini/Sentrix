"""
Number plate text handling: normalisation, format checks, and evidence-based
aggregation of repeated OCR readings of the same tracked vehicle.

Design rules:
- The raw OCR output of every reading is kept; nothing is overwritten.
- Ambiguous characters (O/0, I/1, B/8 ...) are decided by the readings first
  (per-position weighted vote). A character is only swapped afterwards when the
  swap is a known OCR confusion, at most two characters need changing, and the
  result is a valid Indian registration with a real state code. Text that fits
  no known format is left exactly as read, so special and non-standard
  registrations survive. A corrected plate is flagged and scored lower.
- Confidence comes from agreement between readings, not from a single guess.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

INDIAN_STATE_CODES = frozenset({
    "AN", "AP", "AR", "AS", "BR", "CG", "CH", "DD", "DL", "DN", "GA", "GJ", "HP",
    "HR", "JH", "JK", "KA", "KL", "LA", "LD", "MH", "ML", "MN", "MP", "MZ", "NL",
    "OD", "OR", "PB", "PY", "RJ", "SK", "TG", "TN", "TR", "TS", "UA", "UK", "UP", "WB",
})

FORMAT_INDIAN = "indian_standard"
FORMAT_BHARAT = "bharat_series"
FORMAT_OTHER = "nonstandard"
FORMAT_INVALID = "invalid"

_RE_STANDARD = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{4})$")
_RE_BHARAT = re.compile(r"^(\d{2})(BH)(\d{4})([A-Z]{1,2})$")

# Pairs OCR engines commonly confuse. letter -> digit and digit -> letter.
LETTER_TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2",
                   "S": "5", "G": "6", "T": "7", "B": "8", "A": "4"}
DIGIT_TO_LETTER = {"0": "O", "1": "I", "2": "Z", "5": "S", "6": "G", "8": "B", "4": "A", "7": "T"}
_CONFUSABLE = {frozenset(p) for p in (
    "O0", "Q0", "D0", "I1", "L1", "Z2", "S5", "G6", "T7", "B8", "A4", "OQ", "OD", "IL", "UV", "MN", "8S",
)}


def normalize_plate(text: Optional[str]) -> str:
    """Search representation: upper-case letters and digits only."""
    if not text:
        return ""
    norm = re.sub(r"[^A-Z0-9]", "", str(text).upper())
    # The blue "IND" strip on HSRP plates is often read as part of the number.
    if norm.startswith("IND") and len(norm) >= 11:
        norm = norm[3:]
    return norm


def classify_format(norm: str) -> str:
    if not norm:
        return FORMAT_INVALID
    m = _RE_STANDARD.match(norm)
    if m and m.group(1) in INDIAN_STATE_CODES and len(norm) >= 8:
        return FORMAT_INDIAN
    if _RE_BHARAT.match(norm):
        return FORMAT_BHARAT
    if 4 <= len(norm) <= 12 and any(c.isdigit() for c in norm):
        return FORMAT_OTHER
    return FORMAT_INVALID


def is_plausible_plate(norm: str) -> bool:
    return classify_format(norm) != FORMAT_INVALID


def format_display(norm: str) -> str:
    """Human-friendly spacing, e.g. TS09AB1234 -> 'TS 09 AB 1234'."""
    m = _RE_STANDARD.match(norm or "")
    if m and m.group(1) in INDIAN_STATE_CODES:
        return " ".join(g for g in m.groups() if g)
    m = _RE_BHARAT.match(norm or "")
    if m:
        return " ".join(m.groups())
    return norm or ""


def chars_confusable(a: str, b: str) -> bool:
    return a != b and frozenset((a, b)) in _CONFUSABLE


def plate_distance(a: str, b: str) -> float:
    """Edit distance where a confusable substitution costs 0.5 instead of 1."""
    a, b = normalize_plate(a), normalize_plate(b)
    if a == b:
        return 0.0
    prev = [float(j) for j in range(len(b) + 1)]
    for i, ca in enumerate(a, 1):
        cur = [float(i)]
        for j, cb in enumerate(b, 1):
            sub = 0.0 if ca == cb else (0.5 if chars_confusable(ca, cb) else 1.0)
            cur.append(min(prev[j] + 1.0, cur[j - 1] + 1.0, prev[j - 1] + sub))
        prev = cur
    return prev[-1]


def plate_similarity(a: str, b: str) -> float:
    a, b = normalize_plate(a), normalize_plate(b)
    if not a or not b:
        return 0.0
    return max(0.0, 1.0 - plate_distance(a, b) / max(len(a), len(b)))


def _indian_template(length: int) -> Optional[str]:
    """Expected character class per position: L=letter, D=digit, ?=either."""
    # SS DD X.. NNNN ; the series part is 1-3 letters, so only the fixed ends are constrained.
    if length == 10:
        return "LLDDLLDDDD"
    if length == 9:
        return "LLDD?DDDD"          # SS DD S NNNN  or  SS D SS NNNN
    if length == 11:
        return "LLDDLLLDDDD"
    return None


def _fit_indian_format(text: str, max_swaps: int = 2) -> Optional[str]:
    """Try confusable swaps that make `text` a valid Indian plate, else None."""
    template = _indian_template(len(text))
    if template is None:
        return None
    chars = list(text)
    swaps = 0
    for i, want in enumerate(template):
        c = chars[i]
        if want == "L" and c.isdigit():
            if c not in DIGIT_TO_LETTER:
                return None
            chars[i] = DIGIT_TO_LETTER[c]
            swaps += 1
        elif want == "D" and c.isalpha():
            if c not in LETTER_TO_DIGIT:
                return None
            chars[i] = LETTER_TO_DIGIT[c]
            swaps += 1
    if swaps == 0 or swaps > max_swaps:
        return None
    fixed = "".join(chars)
    return fixed if classify_format(fixed) == FORMAT_INDIAN else None


@dataclass
class PlateReading:
    text_raw: str
    text_norm: str
    confidence: float
    engine: str
    quality: float          # crop sharpness; sharper crops get more weight
    timestamp: float

    @property
    def weight(self) -> float:
        return max(0.01, self.confidence) * (1.0 + min(2.0, self.quality / 150.0))


@dataclass
class PlateConsensus:
    text_norm: str = ""
    display: str = ""
    confidence: float = 0.0
    format: str = FORMAT_INVALID
    readings: int = 0
    agreeing: int = 0
    corrected: bool = False       # confusable characters were swapped to fit the format
    reliable: bool = False

    def __bool__(self) -> bool:
        return bool(self.text_norm)


class PlateAggregator:
    """Accumulates OCR readings for one tracked vehicle and votes on the plate."""

    def __init__(self, reliable_confidence: float = 0.6, max_readings: int = 40):
        self.reliable_confidence = reliable_confidence
        self.max_readings = max_readings
        self.readings: List[PlateReading] = []
        self._cached: Optional[PlateConsensus] = None

    def add_reading(self, text_raw: str, confidence: float, engine: str = "",
                    quality: float = 0.0, timestamp: float = 0.0) -> Optional[PlateReading]:
        norm = normalize_plate(text_raw)
        if len(norm) < 4 or len(norm) > 12:
            return None
        reading = PlateReading(str(text_raw), norm, float(max(0.0, min(1.0, confidence))),
                               engine, float(quality), float(timestamp))
        self.readings.append(reading)
        if len(self.readings) > self.max_readings:
            # Drop the weakest reading, never the history as a whole.
            self.readings.remove(min(self.readings, key=lambda r: r.weight))
        self._cached = None
        return reading

    def consensus(self) -> PlateConsensus:
        if self._cached is None:
            self._cached = self._compute()
        return self._cached

    # ------------------------------------------------------------------

    def _compute(self) -> PlateConsensus:
        if not self.readings:
            return PlateConsensus()

        # 1. Dominant length. Readings of other lengths are dropped/extra characters.
        by_len: Dict[int, float] = defaultdict(float)
        for r in self.readings:
            by_len[len(r.text_norm)] += r.weight
        length = max(by_len.items(), key=lambda kv: kv[1])[0]
        aligned = [r for r in self.readings if len(r.text_norm) == length]

        # 2. Weighted per-position vote: the readings themselves settle most ambiguity.
        voted = []
        for pos in range(length):
            scores: Dict[str, float] = defaultdict(float)
            for r in aligned:
                scores[r.text_norm[pos]] += r.weight
            voted.append(max(scores.items(), key=lambda kv: kv[1])[0])
        text = "".join(voted)

        # 3. Format-aware disambiguation, only when the text is not already valid.
        corrected = False
        fmt = classify_format(text)
        if fmt not in (FORMAT_INDIAN, FORMAT_BHARAT):
            fixed = _fit_indian_format(text)
            if fixed:
                text, fmt, corrected = fixed, FORMAT_INDIAN, True

        # 4. Confidence from agreement.
        def agrees(r: PlateReading) -> bool:
            return r.text_norm == text or (corrected and plate_distance(r.text_norm, text) <= 1.0
                                           and len(r.text_norm) == len(text))

        agreeing = [r for r in aligned if agrees(r)]
        total_weight = sum(r.weight for r in self.readings)
        support = sum(r.weight for r in agreeing) / total_weight if total_weight else 0.0
        if agreeing:
            base = sum(r.confidence for r in agreeing) / len(agreeing)
        else:
            # The voted string is a blend no single reading produced: weak evidence.
            base = 0.5 * sum(r.confidence for r in aligned) / len(aligned)
        confidence = base * (0.55 + 0.45 * support)
        if len(agreeing) >= 2:
            boosted = 1.0 - (1.0 - confidence) * (0.75 ** (len(agreeing) - 1))
            # Consecutive frames are correlated (the same smudge misreads the same way
            # every time), so agreement may add at most 0.25 over the best single
            # reading. Many poor readings never add up to a certain one.
            confidence = min(boosted, max(r.confidence for r in agreeing) + 0.25)
        if corrected:
            confidence *= 0.92
        if fmt == FORMAT_OTHER:
            confidence *= 0.85
        elif fmt == FORMAT_INVALID:
            confidence *= 0.5
        confidence = round(min(0.99, max(0.0, confidence)), 4)

        reliable = (
            fmt != FORMAT_INVALID
            and confidence >= self.reliable_confidence
            and (len(agreeing) >= 2 or (len(agreeing) == 1 and agreeing[0].confidence >= 0.85
                                        and fmt in (FORMAT_INDIAN, FORMAT_BHARAT)))
        )
        return PlateConsensus(text_norm=text, display=format_display(text), confidence=confidence,
                              format=fmt, readings=len(self.readings), agreeing=len(agreeing),
                              corrected=corrected, reliable=reliable)
