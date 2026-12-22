"""Draws the extension icon (the pot from the Dish screen) at 16, 32, 48 and 128 px.

Run: python3 icons/make_icon.py icons   (needs Pillow)
"""
from PIL import Image, ImageDraw
import math, sys
N = 1024
SOFT = (245, 230, 221, 255); ACC = (201, 100, 66, 255)
def bez(p0, p1, p2, p3, n=40):
    return [tuple((1-t)**3*a + 3*(1-t)**2*t*b + 3*(1-t)*t**2*c + t**3*d for a, b, c, d in zip(p0, p1, p2, p3)) for t in (i/n for i in range(n+1))]
def make(size, steam=True):
    im = Image.new("RGBA", (N, N), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, N-1, N-1], radius=int(N*0.22), fill=SOFT)
    s = N*(0.80 if size >= 128 else 0.88)/132  # pot spans x 54..186
    ox = (N - 132*s)/2 - 54*s
    top = 22 if steam else 50
    oy = (N - (104-top)*s)/2 - top*s
    P = lambda x, y: (ox + x*s, oy + y*s)
    w = int(N*{16: 0.12, 32: 0.085, 48: 0.065}.get(size, 0.045))
    def line(pts): d.line([P(*p) for p in pts], fill=ACC, width=w, joint="curve")
    def dot(x, y): cx, cy = P(x, y); r = w/2; d.ellipse([cx-r, cy-r, cx+r, cy+r], fill=ACC)
    # body with rounded bottom corners
    body = [(66, 62), (66, 88)] + [(82 - 16*math.cos(a), 88 + 16*math.sin(a)) for a in [i*math.pi/2/12 for i in range(13)]] \
         + [(158, 104)] + [(158 + 16*math.sin(a), 88 + 16*math.cos(a)) for a in [i*math.pi/2/12 for i in range(13)]] + [(174, 62)]
    line(body)
    line([(56, 62), (184, 62)]); line([(66, 72), (54, 72)]); line([(174, 72), (186, 72)])
    line([(104, 62), (104, 58)] + [(120 - 16*math.cos(a), 58 - 16*math.sin(a)) for a in [i*math.pi/24 for i in range(25)]] + [(136, 62)])
    for x, y in ((56, 62), (184, 62), (54, 72), (186, 72)): dot(x, y)
    if steam:
        for x0, y0 in ((98, 44), (120, 40), (142, 44)):
            pts = bez((x0, y0), (x0-6, y0-8), (x0+6, y0-12), (x0, y0-22))
            line(pts); dot(*pts[0]); dot(*pts[-1])
    return im.resize((size, size), Image.LANCZOS)
out = sys.argv[1]
for size in (16, 32, 48, 128):
    make(size, steam=size >= 32).save(f"{out}/icon-{size}.png")

