"""
attestation_parser.py
=====================
Tolerant parser for attestation-style test files (MTT / DMTT) as they come out of
real Word documents.  It understands, in the same file:

  Question headers
      Savol № 7        Savol 11        Savol 1. text      avol № 15 (typo)
      28-savol         34-savol.       33-savol. Vaziyatli keys
      =1.text          6.text (no space after the dot)     13. text
      Vaziyatli keys 26                Savol: text (stem marker)

  Correct-answer markers (any of them, on the option or on its own line)
      ✅ before or after the option        ***      +++
      (To‘g‘ri javob)                      ✅ To‘g‘ri javob: D
      To‘g‘ri javob: C) text               Javob: B

  Structures
      plain 4-option questions
      numbered statements under the stem (1. 2. 3. ... then A) 1, 4, 6)
      matching / ordering questions that contain TWO A) B) C) D) lists
      (definitions first, answer pairs last) - the last list is the answer list
      case questions with several scenario paragraphs and a "Savol:" line

Output dict is identical to QuizSplitter / javob_parser:
    {'question', 'options', 'correct_answer', 'allows_multiple_answers'}
plus 'source_number' (the number printed in the file, when there is one).
`correct_answer` is None when the file gives no answer for that question; the
caller decides what to do with those (the handler reports them to the user).
"""
import logging
import re
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- #
# character classes
# ----------------------------------------------------------------------------- #
_AP = "'’ʻʼ‘`´ʹ"
_MARKS = "✅✔☑✓\ufe0f►▶▸➤➜➔"
_RE_MARKS = re.compile("[" + _MARKS + "]")
_RE_LEAD_MARK = re.compile("^[\\s" + _MARKS + "]+")

_CYR = {"А": "A", "В": "B", "С": "C", "Е": "E", "а": "a", "с": "c", "е": "e"}
_LET = "A-Fa-fАВСЕасе"


def _norm_letter(ch: str) -> str:
    return _CYR.get(ch, ch)


def _strip_marks(text: str) -> Tuple[str, bool]:
    found = bool(_RE_MARKS.search(text))
    return _RE_MARKS.sub("", text).strip(), found


# ----------------------------------------------------------------------------- #
# line classifiers
# ----------------------------------------------------------------------------- #
# "To‘g‘ri javob: D"  /  "Javob: B"  /  "✅ To‘g‘ri javob: A) 1, 2, 3"   (a whole line)
_RE_ANS_LINE = re.compile(
    r"^\W*(?:to[" + _AP + r"]?g[" + _AP + r"]?ri\s+)?javob\s*[:：\-–—]\s*\(?\s*([" + _LET + r"])(?![\w])",
    re.IGNORECASE,
)
# "...text (To‘g‘ri javob)"  /  "...text ✅ To‘g‘ri javob: D"  /  "...text. To‘g‘ri javob:"
_RE_TAIL_ANS = re.compile(
    r"[\s(]*to[" + _AP + r"]?g[" + _AP + r"]?ri\s+javob\s*(?:[:：]\s*\(?\s*([" + _LET + r"])?(?![\w]))?\s*\)?[.\s]*$",
    re.IGNORECASE,
)
_RE_TAIL_STARS = re.compile(r"\s*(?:\*{3,}|\+{3,})\s*$")

# answer option:  "A) x"  "a) x"  "A] x"  "A. x"  "(A) x"
_RE_OPT = re.compile(r"^\(?\s*([" + _LET + r"])\s*([\)\]]|\.(?=\s)|:(?=\s))\s*(.*)$")

# headers
_RE_H_NSAVOL = re.compile(r"^\s*=?\s*(\d{1,4})\s*[-–]\s*savol\b\s*[.:)]?\s*(.*)$", re.IGNORECASE)
_RE_H_SAVOLN = re.compile(
    r"^\s*=?\s*\bs?avol\b\s*(?:№|N[oº°]?\.?|#)?\s*(\d{1,4})\s*[.:)\-–]?\s*(.*)$", re.IGNORECASE)
_RE_H_EQ = re.compile(r"^\s*=\s*(\d{1,4})\s*[.):]?\s*(.*)$")
_RE_H_KEYS = re.compile(
    r"^\s*(?:vaziyatli\s+keys|keys)\s*[№#]?\s*(\d{1,4})\s*[.:]?\s*(.*)$", re.IGNORECASE)
_RE_NUM = re.compile(r"^\s*(\d{1,4})\s*[.)](?!\d)\s*(\S.*)$")
_RE_SAVOL_COLON = re.compile(r"^\s*savol\s*[:：]\s*(.*)$", re.IGNORECASE)

# category words that are headings, not question text
_RE_TITLE = re.compile(
    r"^(?:vaziyatli\s+keys|keys|moslashtirish|moslik|test)\s*[.:]?$", re.IGNORECASE)

# a short "Label:" line (Tushunchalar:, Ta’riflar:, Sabablar:, ...)
_RE_LABEL = re.compile(r"^[^\W\d][^:]{1,38}:$")

# noise lines
_RE_NOISE_LABELS = re.compile(
    r"^(?:javob\s+variantlari|javob\s+variantlar|javoblar|variantlar(?:i)?)\s*:?$", re.IGNORECASE)
_RE_NTEST = re.compile(r"^\s*(\d{1,4})\s*[-–]\s*test\s*$", re.IGNORECASE)
_RE_DATE = re.compile(r"^\d{1,2}\s*[./]\s*\d{1,2}\s*[./]\s*\d{2,4}\.?$")
_RE_PAIRS_NOISE = re.compile(r"^(?:\d\s*[-–—]\s*[a-fA-F]\s*[,;]?\s*){3,}$")
_RE_SEQ_NOISE = re.compile(r"^\d(?:\s*[-–—→>,;]\s*\d){2,}$")
_RE_PATH = re.compile(r"(/Users/|Library/Containers|^\S+\.docx?$)", re.IGNORECASE)
_RE_FILLER = re.compile(r"^[-=+_*~#.\s]{3,}$")


# ----------------------------------------------------------------------------- #
# block model
# ----------------------------------------------------------------------------- #
class _Blk:
    __slots__ = ("num", "explicit", "lines", "n_items", "groups", "letters",
                 "marks", "ans_letter", "tail_letter", "closed")

    def __init__(self, num: Optional[int] = None, explicit: bool = False):
        self.num = num
        self.explicit = explicit
        self.lines: List[tuple] = []          # ("text"|"label"|"item", str) | ("def", g, i)
        self.n_items = 0
        self.groups: List[List[str]] = []     # every A) B) C).. list that was met
        self.letters: List[List[str]] = []    # letters as typed (a / A) for rendering
        self.marks: List[Optional[int]] = []  # index of the marked option, per group
        self.ans_letter: Optional[str] = None
        self.tail_letter: Optional[str] = None
        self.closed = False

    def has_text(self) -> bool:
        return any(l[0] == "text" for l in self.lines)

    def add_text(self, t: str):
        if t:
            self.lines.append(("text", t))

    def new_group(self):
        self.groups.append([])
        self.letters.append([])
        self.marks.append(None)

    def add_option(self, letter: str, text: str, marked: bool):
        if not self.groups:
            self.new_group()
        g = len(self.groups) - 1
        self.groups[g].append(text)
        self.letters[g].append(letter)
        if marked:
            self.marks[g] = len(self.groups[g]) - 1
        self.lines.append(("def", g, len(self.groups[g]) - 1))


class AttestationParser:
    last_warnings: List[str] = []

    # ------------------------------------------------------------------ API --- #
    @classmethod
    def parse(cls, content: str, correct_marker: str = "#") -> List[Dict]:
        cls.last_warnings = []
        try:
            return cls._parse(content or "", correct_marker or "")
        except Exception as e:                                    # never break the bot
            logger.error(f"[AttestationParser] parse failed: {e}", exc_info=True)
            return []

    # --------------------------------------------------------------- lines ---- #
    @staticmethod
    def _expand_lines(text: str) -> List[str]:
        """Soft breaks -> real newlines, and split 'a) .. b) .. c) ..' inline runs."""
        try:
            from handlers.quiz_splitter import QuizSplitter
            return QuizSplitter._expand_lines(text)
        except Exception:
            for b in ("\u2028", "\u2029", "\u000b", "\u0085", "\u0001"):
                text = text.replace(b, "\n")
            return text.split("\n")

    @staticmethod
    def _clean(raw: str) -> Optional[str]:
        ln = (raw.replace("\u00a0", " ").replace("\u200b", "").replace("\u200e", "")
              .replace("\ufeff", "").replace("\t", " ").strip())
        if not ln:
            return None
        if ln.startswith(">"):
            ln = ln.lstrip("> ").strip()
            if not ln:
                return None
        if (_RE_PATH.search(ln) or _RE_NTEST.match(ln) or _RE_DATE.match(ln)
                or _RE_PAIRS_NOISE.match(ln) or _RE_SEQ_NOISE.match(ln)
                or _RE_FILLER.match(ln) or _RE_NOISE_LABELS.match(ln)):
            return None
        ln = re.sub(r"[ ]{2,}", " ", ln)
        if _RE_TITLE.match(ln) and ln.lower().rstrip(".:") != "test":
            return None                     # bare "Vaziyatli keys" / "Moslashtirish" heading
        return ln

    # ------------------------------------------------------------- parsing ---- #
    @classmethod
    def _parse(cls, content: str, marker: str) -> List[Dict]:
        text = content.replace("\r\n", "\n").replace("\r", "\n")
        blocks: List[_Blk] = []
        cur: Optional[_Blk] = None

        def start(num=None, explicit=False, first_text: str = "") -> _Blk:
            nonlocal cur
            cur = _Blk(num, explicit)
            blocks.append(cur)
            first_text = first_text.strip()
            if first_text and not _RE_TITLE.match(first_text.rstrip(".:") + "."):
                cur.add_text(_strip_marks(first_text)[0])
            return cur

        for raw in cls._expand_lines(text):
            ln = cls._clean(raw)
            if not ln:
                continue

            # 1) a stand-alone answer line  ("To‘g‘ri javob: C) text")
            m = _RE_ANS_LINE.match(ln)
            if m:
                if cur is not None and cur.groups:
                    cur.ans_letter = _norm_letter(m.group(1)).upper()
                    cur.closed = True
                continue

            # 2) a leading tick before an option ("✅ b) text")
            lead_marked = False
            lm = _RE_LEAD_MARK.match(ln)
            if lm and lm.end() > 0 and _RE_MARKS.search(lm.group(0)):
                rest = ln[lm.end():]
                if _RE_OPT.match(rest):
                    ln, lead_marked = rest, True

            # 3) explicit headers
            for rx in (_RE_H_NSAVOL, _RE_H_SAVOLN, _RE_H_KEYS, _RE_H_EQ):
                m = rx.match(ln)
                if m:
                    start(int(m.group(1)), True, m.group(2))
                    break
            else:
                m = None
            if m:
                continue

            # 4) answer option
            m = _RE_OPT.match(ln)
            if m and cls._take_option(cur, m, lead_marked, marker):
                continue

            # 5) "Savol: text" -> stem marker (never a header on its own)
            m = _RE_SAVOL_COLON.match(ln)
            if m:
                body = m.group(1).strip()
                if cur is None or cur.groups:
                    start()
                cur.add_text(_strip_marks(body)[0])
                continue

            # 6) numbered line: list item under a stem, or an implicit question header
            m = _RE_NUM.match(ln)
            if m:
                num, body = int(m.group(1)), m.group(2).strip()
                if (cur is not None and not cur.groups and (cur.has_text() or cur.explicit)
                        and num == cur.n_items + 1):
                    cur.n_items += 1
                    cur.lines.append(("item", f"{num}. {_strip_marks(body)[0]}"))
                else:
                    start(num, False, body)
                continue

            # 7) short "Label:" lines
            if _RE_LABEL.match(ln) and cur is not None and not cur.groups and cur.has_text():
                cur.lines.append(("label", ln[:-1].strip()))
                continue

            # 8) free text
            if cur is None:
                start(first_text=ln)
                continue
            if cur.groups:
                last_g = cur.groups[-1]
                prev = last_g[-1] if last_g else ""
                new_q = (cur.closed
                         or (len(last_g) >= 4 and (cur.marks[-1] is not None
                                                   or re.search(r"[.?!;:)”\"’]$", prev))))
                if new_q:
                    start(first_text=ln)
                else:
                    body, has_mark = _strip_marks(ln)
                    last_g[-1] = (last_g[-1] + " " + body).strip()
                    if has_mark:
                        cur.marks[-1] = len(last_g) - 1
                continue
            if _RE_OPT.match(ln):                     # damaged list, e.g. the "A)" line is missing
                cur.lines.append(("raw", _strip_marks(ln)[0]))
            else:
                cur.add_text(_strip_marks(ln)[0])

        quizzes: List[Dict] = []
        for idx, blk in enumerate(blocks, 1):
            q = cls._build(blk, idx)
            if q:
                quizzes.append(q)
        return quizzes

    # -------------------------------------------------------------- options --- #
    @classmethod
    def _take_option(cls, cur: Optional[_Blk], m, lead_marked: bool, marker: str) -> bool:
        """Try to consume an option line. Returns True if consumed."""
        if cur is None:
            return False
        orig_letter = m.group(1)
        letter = _norm_letter(orig_letter).upper()
        sep = m.group(2)
        n = len(cur.groups[-1]) if cur.groups else 0
        expected = chr(65 + n)

        if letter == expected:
            if n == 0 and sep != ")" and sep != "]":
                # "A." / "A:" can start a list only inside a header-introduced question
                if not (cur.explicit and cur.has_text()):
                    return False
        elif letter == "A" and n > 0:
            if sep not in (")", "]"):
                return False
            cur.new_group()                      # second list (matching: answers follow)
        else:
            return False

        body = m.group(3)
        marked = lead_marked
        letter_from_tail = None

        # strip every trailing decoration, in any order, until nothing changes
        while True:
            before = body
            ms = _RE_TAIL_STARS.search(body)
            if ms:
                body, marked = body[:ms.start()], True
            mt = _RE_TAIL_ANS.search(body)
            if mt:
                body, marked = body[:mt.start()], True
                if mt.group(1):
                    letter_from_tail = _norm_letter(mt.group(1)).upper()
            body, mk = _strip_marks(body)
            marked = marked or mk
            if body == before:
                break
        body = body.strip()
        if marker and body.startswith(marker):
            body, marked = body[len(marker):].strip(), True

        cur.add_option(orig_letter, body, marked)
        if letter_from_tail:
            cur.tail_letter = letter_from_tail
        return True

    # ---------------------------------------------------------------- build --- #
    @classmethod
    def _build(cls, blk: _Blk, idx: int) -> Optional[Dict]:
        label = blk.num if blk.num is not None else idx

        usable = [g for g, grp in enumerate(blk.groups) if len(grp) >= 2]
        if not usable:
            if blk.groups or blk.has_text():
                cls.last_warnings.append(f"#{label}: skipped, fewer than 2 options")
            return None
        ans_g = usable[-1]                                  # the LAST list is the answer list
        opts = [o.strip() for o in blk.groups[ans_g]]
        correct = blk.marks[ans_g]

        letter = blk.ans_letter or blk.tail_letter
        if letter:
            from_line = ord(letter) - 65
            if 0 <= from_line < len(opts):
                if correct is not None and correct != from_line:
                    cls.last_warnings.append(
                        f"#{label}: marker on option {chr(65 + correct)} but answer line says {letter} "
                        f"(answer line used)")
                correct = from_line
        if correct is None or not (0 <= correct < len(opts)):
            cls.last_warnings.append(f"#{label}: correct answer not found")
            correct = None

        # merge duplicate options (Telegram polls reject duplicates)
        keep: List[int] = []
        pos: Dict[str, int] = {}
        for i, o in enumerate(opts):
            key = re.sub(r"\s+", " ", o).casefold()
            if key in pos:
                if i == correct:
                    keep[pos[key]] = i
                continue
            pos[key] = len(keep)
            keep.append(i)
        if len(keep) != len(opts):
            cls.last_warnings.append(f"#{label}: {len(opts) - len(keep)} duplicate option(s) merged")
            correct = keep.index(correct) if correct in keep else None
            opts = [opts[i] for i in keep]
            if len(opts) < 2:
                return None

        if any(not o for o in opts):
            cls.last_warnings.append(f"#{label}: empty option text")
            return None

        question = cls._compose_question(blk, ans_g)
        if not question:
            cls.last_warnings.append(f"#{label}: empty question text")
            return None

        return {
            "question": question,
            "options": opts,
            "correct_answer": correct,
            "allows_multiple_answers": False,
            "source_number": blk.num,
        }

    @staticmethod
    def _compose_question(blk: _Blk, ans_g: int) -> str:
        sections: List[List[str]] = []
        last_kind = None
        for entry in blk.lines:
            kind = entry[0]
            if kind == "def":
                g, i = entry[1], entry[2]
                if g == ans_g:
                    continue                        # these are the answer options
                if i >= len(blk.groups[g]):
                    continue
                txt = f"{blk.letters[g][i]}) {blk.groups[g][i].strip()}"
            else:
                txt = entry[1]

            if kind == "text":
                sections.append([txt])
            elif kind == "label":
                sections.append([txt + ":"])
            elif kind == "raw":
                if last_kind in ("raw", "label"):
                    sections[-1].append(txt)
                else:
                    sections.append([txt])
            elif kind == "item":
                if last_kind in ("label", "item"):
                    sections[-1].append(txt)
                else:
                    sections.append([txt])
            else:  # def (a definitions list that precedes the answer list)
                if last_kind in ("label", "def"):
                    sections[-1].append(txt)
                else:
                    sections.append([txt])
            last_kind = kind
        return "\n\n".join("\n".join(s) for s in sections).strip()