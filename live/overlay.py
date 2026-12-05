"""On-screen graphics for Bounce Bhai Live (PIL, 1080x1920): vote card, live tally bar, result card."""
import os
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
W, H = 1080, 1920
COL = {"RED": (255, 46, 92), "BLUE": (36, 150, 255), "GREEN": (40, 232, 120)}
ORDER = ("RED", "BLUE", "GREEN")
_FONTS = {}


def font(size, black=True):
    key = (size, black)
    if key not in _FONTS:
        for p in (os.path.join(ROOT, "assets", "fonts", "NotoSans-Black.ttf" if black else "NotoSans-Bold.ttf"),
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
            if os.path.exists(p):
                _FONTS[key] = ImageFont.truetype(p, size)
                break
        else:
            _FONTS[key] = ImageFont.load_default()
    return _FONTS[key]


def text(d, xy, s, size, fill=(255, 255, 255), anchor="mm", stroke=6, black=True):
    d.text(xy, s, font=font(size, black), fill=fill, anchor=anchor, stroke_width=stroke, stroke_fill=(0, 0, 0))


def _pct(votes):
    tot = sum(votes.values()) or 1
    return {c: votes.get(c, 0) / tot for c in ORDER}


def tally_bar(votes, locked, names=None):
    """Bottom strip (1080x230, RGBA) shown during the race: live split of guesses."""
    im = Image.new("RGBA", (W, 230), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((30, 20, W - 30, 215), 34, fill=(10, 12, 24, 205))
    total = sum(votes.values())
    head = "VOTES LOCKED" if locked else "COMMENT YOUR COLOUR!"
    text(d, (W // 2, 58), head, 40, (255, 226, 70), stroke=4)
    p = _pct(votes)
    x = 60
    for c in ORDER:
        w = (W - 120) / 3
        label = (names or {}).get(c, c)
        d.rounded_rectangle((x + 8, 95, x + w - 8, 195), 26, fill=COL[c] + (255,))
        text(d, (x + w / 2, 128), label[:10], 38, stroke=4)
        text(d, (x + w / 2, 170), f"{votes.get(c, 0)}  ·  {round(p[c] * 100) if total else 0}%", 32, stroke=3, black=False)
        x += w
    return im


def vote_card(bg, votes, seconds_left, board, last, live_hint=True):
    """Full-screen card before each race. bg = PIL RGB frame of the upcoming arena."""
    base = bg.convert("RGB").filter(ImageFilter.GaussianBlur(6))
    base = Image.blend(base, Image.new("RGB", base.size, (6, 8, 18)), 0.55).convert("RGBA")
    d = ImageDraw.Draw(base)
    text(d, (W // 2, 170), "NEXT RACE", 70, (255, 226, 70))
    text(d, (W // 2, 300), str(max(0, int(seconds_left + 0.999))), 190, stroke=10)
    text(d, (W // 2, 455), "KAUN JEETEGA?", 92, stroke=8)
    text(d, (W // 2, 545), "Comment RED, BLUE ya GREEN", 46, stroke=5)
    total = sum(votes.values())
    p = _pct(votes)
    y = 640
    for c in ORDER:
        d.rounded_rectangle((90, y, W - 90, y + 150), 40, fill=(15, 18, 32, 230))
        fillw = int((W - 200) * (p[c] if total else 0))
        if fillw > 40:
            d.rounded_rectangle((100, y + 10, 100 + fillw, y + 140), 32, fill=COL[c] + (255,))
        d.ellipse((120, y + 35, 200, y + 115), fill=COL[c] + (255,), outline=(255, 255, 255, 255), width=5)
        text(d, (240, y + 75), c, 64, anchor="lm", stroke=6)
        text(d, (W - 130, y + 75), f"{votes.get(c, 0)}", 64, anchor="rm", stroke=6)
        y += 180
    y += 20
    if board:
        d.rounded_rectangle((90, y, W - 90, y + 90 + 62 * len(board)), 36, fill=(15, 18, 32, 220))
        text(d, (W // 2, y + 48), "TOP GUESSERS", 46, (255, 226, 70), stroke=4)
        yy = y + 110
        for i, (name, pts) in enumerate(board):
            text(d, (140, yy), f"{i + 1}. {name[:18]}", 42, anchor="lm", stroke=4, black=False)
            text(d, (W - 140, yy), f"{pts} pts", 42, anchor="rm", stroke=4, black=False)
            yy += 62
        y = yy + 20
    if last:
        text(d, (W // 2, min(H - 150, y + 40)), last, 40, (200, 210, 255), stroke=4, black=False)
    if live_hint:
        text(d, (W // 2, H - 80), "Sahi guess = +1 point  ·  Subscribe for more races", 34, (220, 220, 220), stroke=3, black=False)
    return base.convert("RGB")


def result_card(bg, winners, votes, correct_names, n_correct):
    base = bg.convert("RGB").filter(ImageFilter.GaussianBlur(8))
    base = Image.blend(base, Image.new("RGB", bg.size, (6, 8, 18)), 0.6).convert("RGBA")
    d = ImageDraw.Draw(base)
    if len(winners) == 1:
        c = winners[0]
        text(d, (W // 2, 520), f"{c} WINS!", 140, COL.get(c, (255, 255, 255)), stroke=12)
    else:
        text(d, (W // 2, 520), "PHOTO FINISH TIE!", 96, (255, 226, 70), stroke=10)
    total = sum(votes.values())
    if total:
        text(d, (W // 2, 700), f"{n_correct} of {total} guessed right", 58, stroke=6)
        if correct_names:
            text(d, (W // 2, 790), "+1 point:", 46, (255, 226, 70), stroke=4)
            yy = 860
            for nm in correct_names[:6]:
                text(d, (W // 2, yy), nm[:22], 44, stroke=4, black=False)
                yy += 60
    else:
        text(d, (W // 2, 700), "Next race: comment your colour!", 54, stroke=5)
    return base.convert("RGB")
