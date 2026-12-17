"""Trim the frames baked into the 2015 photos, so the remake shows the photos themselves.

In 2015 the class ran most photos through a photo tool that drew a frame into the picture: a flat grey
ground, on some presets a drop shadow to the bottom right, then a white mat or a black rule. White-mat presets
may also draw a thin rule or corner brackets just inside the mat, or round the photo's corners. Collages, logos
and scans on a white or black margin have no grey ground and are left alone, as are files in formats other than JPEG.

The measurements work from the outside in and trust the frame's regularity rather than the photo's content:
a photo edge in the mat's own colour (white sky after a white mat) must not be mistaken for a wider mat."""
from PIL import Image, ImageChops, JpegImagePlugin

GROUND = (150, 240)        # grey levels a frame's ground can have
TOL = 12                   # "in the ground colour"
FLAT_TOL, FLAT_SHARE = 20, .96
MIN_BAND = 5               # a ground narrower than this is not a frame
MAX_RING = 16              # widest mat or rule
SIDES = ("top", "left", "bottom", "right")
OPPOSITE = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}
QUALITY = 92               # re-encoding: median PSNR 38.7 dB against the 2015 pixels (worst 33.9), 2/3 the bytes


def _median(hist, n):
    acc = 0
    for value, count in enumerate(hist):
        acc += count
        if acc * 2 >= n:
            return value
    return 255


def _share(strip, colour, tol):
    """Share of the strip's pixels within tol of colour on every channel."""
    r, g, b = ImageChops.difference(strip, Image.new("RGB", strip.size, colour)).split()
    worst = ImageChops.lighter(ImageChops.lighter(r, g), b)
    return sum(worst.histogram()[:tol + 1]) / (strip.width * strip.height)


def _flat(strip):
    """(median colour, share of pixels near it) of a one-pixel strip."""
    n = strip.width * strip.height
    hist = strip.histogram()
    median = tuple(_median(hist[i * 256:(i + 1) * 256], n) for i in range(3))
    return median, _share(strip, median, FLAT_TOL)


def _close(a, b, tol=TOL):
    return max(abs(a[i] - b[i]) for i in range(3)) <= tol


def _neutral(c, spread=10):
    return max(c) - min(c) <= spread


def _white(c):
    return min(c) >= 228 and _neutral(c, 12)


def _pale(c):
    return sum(c) >= 3 * 222      # also the semi-transparent white of brackets drawn over a coloured photo


def _tinted(line, inner, step, share):
    """Is the line lighter (or darker) than the photo just inside it nearly all along? Pixels where the photo
    is itself about as light (or dark) as a rule could be are left out of the count."""
    pairs = [(sum(a), sum(b)) for a, b in zip(line, inner)]
    lit = [(a, b) for a, b in pairs if b < 600]
    dim = [(a, b) for a, b in pairs if b > 150]
    return ((len(lit) >= .3 * len(line) and sum(a - b >= step for a, b in lit) >= share * len(lit)) or
            (len(dim) >= .3 * len(line) and sum(b - a >= step for a, b in dim) >= share * len(dim)))


def frame_insets(im):
    """Pixels to remove as (left, top, right, bottom), or None when the photo has no frame."""
    im = im.convert("RGB")
    w, h = im.size
    px = im.load()
    depth = {"top": h, "bottom": h, "left": w, "right": w}

    def strip(side, k, lo=0.0, hi=1.0):
        """Line k from the edge on that side; lo/hi keep only the middle of it."""
        if side in ("top", "bottom"):
            y = k if side == "top" else h - 1 - k
            return im.crop((int(w * lo), y, int(w * hi), y + 1))
        x = k if side == "left" else w - 1 - k
        return im.crop((x, int(h * lo), x + 1, int(h * hi)))

    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
    ground = tuple(sorted(c[i] for c in corners)[2] for i in range(3))
    if not (_neutral(ground, 8) and GROUND[0] <= min(ground) and max(ground) <= GROUND[1]
            and all(_close(c, ground) for c in corners)):
        return None

    # 1. the grey ground: whole lines in the ground colour
    band = {}
    for s in SIDES:
        k = 0
        while k < depth[s] // 4 and _share(strip(s, k), ground, TOL) >= .98:
            k += 1
        if k < MIN_BAND:
            return None
        band[s] = k

    # 2. drop shadow on the bottom and right: darker grey lines that fade back to the ground towards the far
    #    end of the photo (a shadow is offset), where a mat or rule keeps its colour to the end
    shadow = dict.fromkeys(SIDES, 0)
    for s in ("bottom", "right"):
        k = band[s]
        while k < depth[s] // 4:
            median, share = _flat(strip(s, k, .2, .8))
            near = px[band["left"] + 1, h - 1 - k] if s == "bottom" else px[w - 1 - k, band["top"] + 1]
            fades = max(abs(near[i] - ground[i]) for i in range(3)) < max(abs(near[i] - median[i]) for i in range(3))
            if not (share >= .9 and _neutral(median) and max(median) < min(ground) - 6 and fades):
                break
            k += 1
        shadow[s] = k - band[s]

    # 3. mat or rule: white or black lines, with at most one blended line in a row
    ring, first = {}, {}
    for s in SIDES:
        k = start = band[s] + shadow[s]
        blend = False
        while k - start < MAX_RING and k < depth[s] // 3:
            segment = strip(s, k, .2, .8)
            if _share(segment, (255, 255, 255), 30) >= .9:
                kind = "white"
            elif _share(segment, (0, 0, 0), 70) >= .85:
                kind = "black"
            elif _flat(segment)[1] >= FLAT_SHARE:
                kind = "blend"
            else:
                break
            if kind == "blend":
                if blend:
                    break
                blend = True
            else:
                if first.setdefault(s, kind) != kind:
                    break             # white after a black rule (or black after a white mat) is the photo
                blend = False
            k += 1
        ring[s] = k - start
    # A photo edge in the mat's own colour makes that side look wider than it is. Mats are about equally wide
    # all round, so no side may run more than three lines past the second narrowest; the last line of the
    # mat is blended with the photo, so one more line goes.
    cap = sorted(ring.values())[1] + 3
    inset = {s: band[s] + shadow[s] + min(ring[s], cap) + 1 for s in SIDES}
    mat = first.get("top") == first.get("left") == "white"

    def line(s, k):
        """Line k inside the current crop, as pixels."""
        x0, y0, x1, y1 = inset["left"], inset["top"], w - inset["right"], h - inset["bottom"]
        if s == "top":
            return [px[x, y0 + k] for x in range(x0, x1)]
        if s == "bottom":
            return [px[x, y1 - 1 - k] for x in range(x0, x1)]
        if s == "left":
            return [px[x0 + k, y] for y in range(y0, y1)]
        return [px[x1 - 1 - k, y] for y in range(y0, y1)]

    if mat:
        # 4. thin rules and corner brackets inside the mat: a pale line over both ends of a side, or a line
        #    lighter or darker than the photo all along it, at about the same depth on opposite sides (the tool
        #    drew them symmetrically; a photo rarely is). Brackets are L-shaped and rules go all round, so what
        #    one pair of sides shows, all four have.
        end = max(4, int(.1 * min(w - inset["left"] - inset["right"], h - inset["top"] - inset["bottom"])))
        found = {}
        for s in SIDES:
            found[s] = set()
            for k in range(6):
                ln = line(s, k)
                bracket = all(sum(map(_pale, part)) >= .8 * len(part) for part in (ln[:end], ln[-end:]))
                if bracket or _tinted(ln, line(s, k + 4), 48, .85):
                    found[s].add(k)
        paired = [k for s in SIDES for k in found[s] if found[OPPOSITE[s]] & {k - 1, k, k + 1}]
        if paired:
            for s in SIDES:
                inset[s] += max(paired) + 1

        # 5. rounded photo corners leave a small wedge of mat in the corners, at least as long along both edges
        #    as on the diagonal; pale photo content (sky, paper) runs on along the edges instead
        def run(x, y, dx, dy, limit):
            t = 0
            while t < limit and _white(px[x + dx * t, y + dy * t]):
                t += 1
            return t
        most_d, most_e = max(8, round(.02 * min(w, h))), max(24, round(.06 * min(w, h)))
        x0, y0, x1, y1 = inset["left"], inset["top"], w - inset["right"], h - inset["bottom"]
        wedges = []
        for cx, cy, dx, dy in ((x0, y0, 1, 1), (x1 - 1, y0, -1, 1), (x0, y1 - 1, 1, -1), (x1 - 1, y1 - 1, -1, -1)):
            d = run(cx, cy, dx, dy, most_d + 1)
            along = (run(cx, cy, dx, 0, most_e), run(cx, cy, 0, dy, most_e))
            if 1 <= d <= most_d and d <= min(along) and max(along) < most_e:
                wedges.append(d)
        if len(wedges) >= 2:
            for s in SIDES:
                inset[s] += max(wedges) + 1

    # 6. the seam: an outermost line still tinted by the frame next to it goes too
    for s in SIDES:
        if _tinted(line(s, 0), line(s, 3), 36, .7):
            inset[s] += 1

    if any(inset[s] > depth[s] * .3 for s in SIDES):
        return None
    return inset["left"], inset["top"], inset["right"], inset["bottom"]


def trim_frame(src, dest):
    """Write the photo at src to dest without its baked-in frame and return the insets (left, top, right,
    bottom); return None and leave dest alone when there is no frame to trim."""
    with Image.open(src) as im:
        if im.format not in ("JPEG", "MPO"):          # MPO: a camera JPEG with an extra preview image
            return None
        insets = frame_insets(im)
        if not insets:
            return None
        left, top, right, bottom = insets
        sampling = JpegImagePlugin.get_sampling(im)
        photo = im.convert("RGB").crop((left, top, im.width - right, im.height - bottom))
        # No EXIF is written: every framed photo has orientation 1 or none, so nothing turns.
        photo.save(dest, "JPEG", quality=QUALITY, optimize=True, subsampling=sampling if sampling >= 0 else 2,
                   icc_profile=im.info.get("icc_profile"))
    return insets
