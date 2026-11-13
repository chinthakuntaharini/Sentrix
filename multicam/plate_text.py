"""
Number plate text handling: normalisation, format checks, and evidence-based
aggregation of repeated OCR readings of the same tracked vehicle.

Design rules:
- The raw OCR output of every reading is kept; nothing is overwritten.
- Ambiguous characters (O/0, I/1, B/8 ...) are decided by the readings first
  (per-position weighted vote). When the plain vote is not a valid registration,
  the vote is repeated inside each Indian layout (state code, 1-2 district
  digits, 0-3 series letters, 4 digits): every position then takes the
  best-supported character of the kind the layout expects, so a letter read by
  one frame can settle a slot other frames read as a digit. A character no
  reading supports is only swapped in when the swap is a known OCR confusion and
  at most two such swaps are needed. Text that fits no known format is left
  exactly as read, so special and non-standard registrations survive. A
  corrected plate is flagged and scored lower.
- Confidence comes from agreement between readings, not from a single guess.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

INDIAN_STATE_CODES = frozenset({
    "AN", "AP", "AR", "AS", "BR", "CG", "CH", "DD", "DL", "DN", "GA", "GJ", "HP",
    "HR", "JH", "JK", "KA", "KL", "LA", "LD", "MH", "ML", "MN", "MP", "MZ", "NL",
    "OD", "OR", "PB", "PY", "RJ", "SK", "TG", "TN", "TR", "TS", "UA", "UK", "UP", "WB",
})
_STATE_CODES_SORTED = tuple(sorted(INDIAN_STATE_CODES))

FORMAT_INDIAN = "indian_standard"
FORMAT_BHARAT = "bharat_series"
FORMAT_OTHER = "nonstandard"
FORMAT_INVALID = "invalid"

_RE_STANDARD = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{4})$")
_RE_BHARAT = re.compile(r"^(\d{2})(BH)(\d{4})([A-Z]{1,2})$")
_RE_EMBEDDED_INDIAN = re.compile(r"(?:^|[^A-Z])([A-Z]{2}\d{1,2}[A-Z]{0,3}\d{4})(?!\d)")
_RE_EMBEDDED_BHARAT = re.compile(r"(\d{2}BH\d{4}[A-Z]{1,2})")
_RE_INVERTED_INDIAN = re.compile(r"^([A-Z]{0,3}\d{4})([A-Z]{2}\d{1,2})$")

# Pairs OCR engines commonly confuse. letter -> digit and digit -> letter.
LETTER_TO_DIGIT = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "Z": "2",
                   "S": "5", "G": "6", "T": "7", "B": "8", "A": "4"}
DIGIT_TO_LETTER = {"0": "O", "1": "I", "2": "Z", "5": "S", "6": "G", "8": "B", "4": "A", "7": "T"}
_CONFUSABLE = {frozenset(p) for p in (
    "O0", "Q0", "D0", "I1", "L1", "Z2", "S5", "G6", "T7", "B8", "A4", "OQ", "OD", "IL", "UV", "MN", "8S",
    # Seen on Indian HSRP plates in Sentrix's own history: TG read as TC / IG / 1G, KA..MN as HN.
    "CG", "IT", "1T", "HN", "HM", "TC", "IG", "1G", "1S",
)}
# When a layout needs a character of the other kind, these are tried in this order.
# Series letters never use I or O on Indian registrations, so 0 -> D and 1 -> L come first there.
_LETTERS_FOR = {"0": "ODQ", "1": "ILT", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
_SERIES_LETTERS_FOR = {"0": "DQ", "1": "LT", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
# Only Delhi issues single-digit district codes (DL 7C Q 1939); elsewhere it is always two digits.
_SINGLE_DIGIT_DISTRICT_STATES = frozenset({"DL"})
_DIGITS_FOR = {"O": "0", "Q": "0", "D": "0", "I": "1", "L": "1", "T": "71", "Z": "2", "S": "5",
               "G": "6", "B": "8", "A": "4"}


def normalize_plate(text: Optional[str]) -> str:
    """Search representation: upper-case letters and digits only."""
    if not text:
        return ""
    norm = re.sub(r"[^A-Z0-9]", "", str(text).upper())
    # The blue "IND" strip on HSRP plates is often read as part of the number.
    if norm.startswith("IND") and len(norm) >= 11:
        norm = norm[3:]
    elif (norm.startswith("I") or norm.startswith("1")) and len(norm) in (10, 11) and norm[1:3] in INDIAN_STATE_CODES:
        norm = norm[1:]
    # Inverted two-line plate (e.g. bottom line read first: AQ3468AP22 -> AP22AQ3468)
    m_inv = _RE_INVERTED_INDIAN.match(norm)
    if m_inv and m_inv.group(2)[:2] in INDIAN_STATE_CODES:
        norm = m_inv.group(2) + m_inv.group(1)
    # Strip stray single leading/trailing char if 11 chars and inner 10 chars is an Indian plate
    if len(norm) == 11 and (norm[-1].isdigit() or norm[-1] in "I13"):
        core = norm[:-1]
        if core[:2] in INDIAN_STATE_CODES and (classify_format(core) == FORMAT_INDIAN or core[-4:].isdigit()):
            norm = core
    elif len(norm) == 11 and (norm[0].isdigit() or norm[0] in "I1"):
        core = norm[1:]
        if core[:2] in INDIAN_STATE_CODES and (classify_format(core) == FORMAT_INDIAN or core[-4:].isdigit()):
            norm = core
    # If the text has stray prefix/suffix noise (e.g. 1TG01Z0010, TG34T0817HD) around a valid Indian or Bharat plate
    m_ind = _RE_EMBEDDED_INDIAN.search(norm)
    if m_ind and m_ind.group(1)[:2] in INDIAN_STATE_CODES and len(m_ind.group(1)) >= 8:
        return m_ind.group(1)
    m_bh = _RE_EMBEDDED_BHARAT.search(norm)
    if m_bh:
        return m_bh.group(1)
    return norm


def classify_format(norm: str) -> str:
    if not norm:
        return FORMAT_INVALID
    m = _RE_STANDARD.match(norm)
    if m and m.group(1) in INDIAN_STATE_CODES and len(norm) >= 8 and int(m.group(2)) > 0:
        return FORMAT_INDIAN
    if _RE_BHARAT.match(norm):
        return FORMAT_BHARAT
    # Special and foreign registrations: letters and digits. Digits alone ('0000', '8197') are
    # a parking-bay number, a phone number on a sign, or half a plate - not a registration.
    if 5 <= len(norm) <= 12 and any(c.isdigit() for c in norm) and any(c.isalpha() for c in norm):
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


def _layouts(length: int) -> List[str]:
    """Indian registration layouts with `length` characters, most common first.

    'S' = state-code letter (decided as a pair against the real codes), 'D' = digit,
    'L' = series letter; lower-case letters are literal (the BH of Bharat-series plates).
    """
    layouts = []
    for district in (2, 1):
        for series in (2, 1, 3, 0):
            if 2 + district + series + 4 == length:
                layouts.append("SS" + "D" * district + "L" * series + "DDDD")
    if length in (9, 10):
        layouts.append("DDbhDDDD" + "L" * (length - 8))
    return layouts


def _series_uses_i_or_o(norm: str) -> bool:
    """Indian series letters skip I and O, so a standard plate showing one there is a misread."""
    m = _RE_STANDARD.match(norm or "")
    return bool(m and m.group(1) in INDIAN_STATE_CODES and set(m.group(3)) & {"I", "O"})


def _support(table: Dict[str, float], char: str) -> Tuple[float, float]:
    """(weight of readings showing exactly `char`, weight of readings showing a confusable of it)."""
    return table.get(char, 0.0), sum(w for c, w in table.items() if chars_confusable(c, char))


def _position_candidates(table: Dict[str, float], kind: str) -> str:
    """Characters a layout position may take, in tie-break order (seen in the readings first)."""
    if kind.islower():
        return kind.upper()
    seen = sorted(table, key=lambda c: -table[c])
    if kind == "D":
        mapped = "".join(_DIGITS_FOR.get(c, "") for c in seen if c.isalpha())
        return "".join(dict.fromkeys([c for c in seen if c.isdigit()] + list(mapped)))
    lookup = _SERIES_LETTERS_FOR if kind == "L" else _LETTERS_FOR
    mapped = "".join(lookup.get(c, "") for c in seen if c.isdigit())
    if kind == "L":
        mapped += "".join("DQ" if c == "O" else "LT" if c == "I" else "" for c in seen)
    letters = [c for c in seen if c.isalpha() and not (kind == "L" and c in "IO")]
    return "".join(dict.fromkeys(letters + list(mapped)))


def _decode_layout(tables: Sequence[Dict[str, float]], layout: str) -> Optional[Tuple[str, float, int]]:
    """Best text for one layout from per-position vote tables.

    Returns (text, support, swaps) where swaps counts positions no reading showed
    exactly (filled from an OCR confusion), or None when some position has no
    supporting reading at all.
    """
    chars: List[str] = []
    total, swaps = 0.0, 0
    district = (layout.index("L") if "L" in layout else len(layout) - 4) - 2
    states = _STATE_CODES_SORTED if district == 2 else sorted(_SINGLE_DIGIT_DISTRICT_STATES)
    i = 0
    while i < len(layout):
        if layout[i] == "S":
            best = None
            for code in states:
                score, missing = 0.0, 0
                for k in (0, 1):
                    exact, near = _support(tables[i + k], code[k])
                    if exact <= 0 and near <= 0:
                        break
                    score += exact + 0.5 * near
                    missing += exact <= 0
                else:
                    if best is None or (score, -missing) > (best[1], -best[2]):
                        best = (code, score, missing)
            if best is None:
                return None
            chars.extend(best[0])
            total += best[1]
            swaps += best[2]
            i += 2
            continue
        best = None
        for c in _position_candidates(tables[i], layout[i]):
            exact, near = _support(tables[i], c)
            score = exact + 0.5 * near
            if score > 0 and (best is None or score > best[1]):
                best = (c, score, exact <= 0)
        if best is None:
            return None
        chars.append(best[0])
        total += best[1]
        swaps += best[2]
        i += 1
    return "".join(chars), total, swaps


def _decode_indian(tables: Sequence[Dict[str, float]], max_swaps: int = 3) -> Optional[Tuple[str, int]]:
    """The best-supported valid Indian reading of the vote tables: (text, swaps), else None."""
    best = None
    for layout in _layouts(len(tables)):
        decoded = _decode_layout(tables, layout)
        if decoded is None or decoded[2] > max_swaps:
            continue
        text, support, swaps = decoded
        if classify_format(text) not in (FORMAT_INDIAN, FORMAT_BHARAT):
            continue
        if best is None or (support, -swaps) > (best[1], -best[2]):
            best = (text, support, swaps)
    return (best[0], best[2]) if best else None


def _fit_indian_format(text: str, max_swaps: int = 3) -> Optional[str]:
    """Try confusable swaps that make one reading a valid Indian plate, else None."""
    decoded = _decode_indian([{c: 1.0} for c in text], max_swaps)
    if decoded is None or decoded[1] == 0:
        return None
    return decoded[0]


def consistent_reading(reading: str, text: str, max_diffs: int = 2) -> bool:
    """True when `reading` differs from `text` only by a few known OCR confusions."""
    if len(reading) != len(text):
        return False
    diffs = [(a, b) for a, b in zip(reading, text) if a != b]
    return len(diffs) <= max_diffs and all(chars_confusable(a, b) for a, b in diffs)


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
    support: float = 0.0          # share of the reading weight that agrees with the text
    best_reading: float = 0.0     # confidence of the strongest single reading that agrees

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

    @staticmethod
    def _plausibility(norm: str) -> float:
        """How much a reading's length should count when choosing the plate length.

        Valid registrations count fully; short fragments ('8197', 'HR6824' - half a
        plate, or a sticker) must not out-vote complete readings of the plate.
        """
        if classify_format(norm) in (FORMAT_INDIAN, FORMAT_BHARAT):
            return 3.5
        if 7 <= len(norm) <= 11:
            return 3.0 if _fit_indian_format(norm) else 1.2
        return 0.15

    def _decode_length(self, length: int) -> Tuple[str, str, bool, List[Tuple[str, float, PlateReading]]]:
        """Vote on the plate assuming it has `length` characters: (text, format, corrected, aligned)."""
        aligned: List[Tuple[str, float, PlateReading]] = [
            (r.text_norm, r.weight, r) for r in self.readings if len(r.text_norm) == length]

        def tables(rows) -> List[Dict[str, float]]:
            out: List[Dict[str, float]] = [defaultdict(float) for _ in range(length)]
            for text, weight, _ in rows:
                for pos, c in enumerate(text):
                    out[pos][c] += weight
            return out

        def vote(tabs) -> str:
            return "".join(max(t.items(), key=lambda kv: kv[1])[0] if t else "?" for t in tabs)

        # Readings with one stray character at either end (plate border, hologram, the
        # IND strip) still carry evidence: align them to the vote at half weight.
        preliminary = vote(tables(aligned))
        for r in self.readings:
            if len(r.text_norm) != length + 1:
                continue
            # The window that matches the vote so far; a plausible registration breaks ties.
            window = max((r.text_norm[1:], r.text_norm[:-1]),
                         key=lambda w: sum(a == b for a, b in zip(w, preliminary)) + self._plausibility(w))
            if not aligned or sum(a == b for a, b in zip(window, preliminary)) >= length - 2:
                aligned.append((window, 0.5 * r.weight, r))
                preliminary = vote(tables(aligned))

        # Weighted per-position vote: the readings themselves settle most ambiguity.
        tabs = tables(aligned)
        text = vote(tabs)

        # Format-aware decoding, only when the vote is not already a valid registration.
        corrected = False
        fmt = classify_format(text)
        if fmt not in (FORMAT_INDIAN, FORMAT_BHARAT) or _series_uses_i_or_o(text):
            decoded = _decode_indian(tabs, max_swaps=3)
            if decoded:
                text, swaps = decoded
                fmt, corrected = classify_format(text), swaps > 0
        return text, fmt, corrected, aligned

    def _compute(self) -> PlateConsensus:
        if not self.readings:
            return PlateConsensus()

        # 1. Dominant length, favouring complete registrations over fragments.
        by_len: Dict[int, float] = defaultdict(float)
        for r in self.readings:
            by_len[len(r.text_norm)] += r.weight * self._plausibility(r.text_norm)
        length = max(by_len.items(), key=lambda kv: kv[1])[0]

        # 2-5. Vote, decode and score. When the readings carry a stray character (at
        #      different ends in different frames) the plate is one character shorter
        #      than the readings: that interpretation is scored too and the one the
        #      readings agree with best is kept.
        best = self._score(*self._decode_length(length))
        if length - 1 >= 7:
            shorter = self._score(*self._decode_length(length - 1))
            if (shorter.format in (FORMAT_INDIAN, FORMAT_BHARAT)
                    and (shorter.support, shorter.confidence) > (best.support, best.confidence)):
                best = shorter
        return best

    def _score(self, text: str, fmt: str, corrected: bool,
               aligned: List[Tuple[str, float, PlateReading]]) -> PlateConsensus:
        # Confidence from agreement. A reading agrees when it shows the text, or the
        #    text up to known OCR confusions; fragments of the text neither help nor hurt.
        def agreement(r: PlateReading) -> float:
            if r.text_norm == text:
                return 1.0
            if consistent_reading(r.text_norm, text):
                return 0.8
            if len(r.text_norm) == len(text) + 1 and any(
                    consistent_reading(w, text, 1) for w in (r.text_norm[1:], r.text_norm[:-1])):
                return 0.6                              # the plate plus one stray character
            return 0.0

        scored = [(r, agreement(r)) for r in self.readings]
        agreeing = [(r, a) for r, a in scored if a > 0]
        counted = [r for r, a in scored if a > 0 or not (len(r.text_norm) <= 6 and r.text_norm in text)]
        total_weight = sum(r.weight for r in counted)
        support = sum(r.weight * a for r, a in agreeing) / total_weight if total_weight else 0.0
        if agreeing:
            base = sum(r.confidence * a for r, a in agreeing) / sum(a for _, a in agreeing)
        else:
            # The voted string is a blend no single reading produced: weak evidence.
            base = 0.5 * sum(r.confidence for _, _, r in aligned) / len(aligned)
        confidence = base * (0.55 + 0.45 * support)
        if len(agreeing) >= 2:
            boosted = 1.0 - (1.0 - confidence) * (0.75 ** (len(agreeing) - 1))
            # Consecutive frames are correlated (the same smudge misreads the same way
            # every time), so agreement may add at most 0.25 over the best single
            # reading. Many poor readings never add up to a certain one.
            confidence = min(boosted, max(r.confidence for r, _ in agreeing) + 0.25)
        if corrected:
            confidence *= 0.92
        if fmt == FORMAT_OTHER:
            confidence *= 0.85
        elif fmt == FORMAT_INVALID:
            confidence *= 0.5
        confidence = round(min(0.99, max(0.0, confidence)), 4)

        single_ok = (
            len(agreeing) == 1
            and fmt in (FORMAT_INDIAN, FORMAT_BHARAT)
            and (agreeing[0][0].confidence >= 0.70 or (not corrected and agreeing[0][0].confidence >= 0.65))
        )
        reliable = (
            fmt != FORMAT_INVALID
            and (
                (confidence >= self.reliable_confidence and (len(agreeing) >= 2 or single_ok or (len(agreeing) == 1 and agreeing[0][0].confidence >= 0.85)))
                or (fmt in (FORMAT_INDIAN, FORMAT_BHARAT) and len(agreeing) >= 2 and confidence >= 0.50)
            )
        )
        return PlateConsensus(text_norm=text, display=format_display(text), confidence=confidence,
                              format=fmt, readings=len(self.readings), agreeing=len(agreeing),
                              corrected=corrected, reliable=reliable, support=round(support, 4),
                              best_reading=max((r.confidence for r, _ in agreeing), default=0.0))
