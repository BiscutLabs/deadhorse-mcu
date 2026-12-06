"""Build a 6.4 x 6.4 km PBR rural valley with airfield, rolling 3D hills, dense forests, towns, and infrastructure."""
import math
from pathlib import Path
import random
import sys
import xml.etree.ElementTree as ET


VISUAL_LAYERS = (
    # (mesh_name, albedo_tex, normal_tex, roughness_tex, roughness, metalness, cast_shadows, emissive)
    ("ground", "airfield.jpg", "airfield_n.jpg", "airfield_r.jpg", 0.90, 0.0, False, False),
    ("pastures", "farmland.jpg", "farmland_n.jpg", "farmland_r.jpg", 0.90, 0.0, False, False),
    ("terrain", "farmland.jpg", "farmland_n.jpg", "farmland_r.jpg", 0.92, 0.0, False, False),
    ("pad", "helipad.jpg", "helipad_n.jpg", None, 0.85, 0.0, False, False),
    ("hills", "mountains.jpg", "mountains_n.jpg", None, 0.96, 0.0, False, False),
    ("buildings", "arch_atlas.jpg", "arch_atlas_n.jpg", "arch_atlas_r.jpg", 0.78, 0.14, True, False),
    ("glass", "glass.jpg", None, None, 0.08, 0.28, False, False),
    ("trunks", "bark.jpg", "bark_n.jpg", None, 0.94, 0.0, True, False),
    ("conifers", "pine.jpg", "pine_n.jpg", None, 0.88, 0.0, True, False),
    ("deciduous", "leaves.jpg", "leaves_n.jpg", None, 0.85, 0.0, True, False),
    ("sky", "clouds.jpg", None, None, 1.0, 0.0, False, True),
)

WORLD_HALF = 3800.0  # 7.6 x 7.6 km valley floor (well beyond +-3.5 km flyable area)


def add_visuals(world, folder):
    ET.SubElement(world.find("scene"), "grid").text = "false"
    field = world.find("./model[@name='field']/link")
    for visual in field.findall("visual"):
        field.remove(visual)
    for name, albedo, normal, rough_map, roughness, metalness, shadows, emissive in VISUAL_LAYERS:
        visual = ET.SubElement(field, "visual", name="rural_" + name)
        ET.SubElement(visual, "cast_shadows").text = str(shadows).lower()
        mesh = ET.SubElement(ET.SubElement(visual, "geometry"), "mesh")
        ET.SubElement(mesh, "uri").text = f"{folder}/{name}.obj"
        material = ET.SubElement(visual, "material")
        ET.SubElement(material, "ambient").text = "0.82 0.84 0.86 1"
        ET.SubElement(material, "diffuse").text = "1 1 1 1"
        ET.SubElement(material, "specular").text = "0.18 0.18 0.18 1"
        metal = ET.SubElement(ET.SubElement(material, "pbr"), "metal")
        ET.SubElement(metal, "albedo_map").text = f"{folder}/{albedo}"
        if normal:
            nmap = ET.SubElement(metal, "normal_map")
            nmap.set("type", "tangent")
            nmap.text = f"{folder}/{normal}"
        if rough_map:
            ET.SubElement(metal, "roughness_map").text = f"{folder}/{rough_map}"
        if emissive:
            ET.SubElement(metal, "emissive_map").text = f"{folder}/{albedo}"
        ET.SubElement(metal, "metalness").text = f"{metalness:.2f}"
        ET.SubElement(metal, "roughness").text = f"{roughness:.2f}"


def _creek_x(y_m):
    """Winding valley river centerline X (metres) as a function of Y (metres)."""
    return -380.0 + 210.0 * math.sin(y_m / 360.0 + 0.4) + 0.24 * y_m


def _smoothstep(edge0, edge1, x):
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


def terrain_z(x, y):
    """Continuous 3D rolling-hills elevation (m) across the 6.4 x 6.4 km flyable valley.

    Returns 0.0 inside the flat airfield basin and along the winding river channel, rising
    smoothly into 25..155 m hills, ridges, saddles, and buttes everywhere else.
    """
    # Flat airfield basin centered on the runway/apron/village floor (x in [-270,450], y in [-230,230]).
    dx_b = max(0.0, abs(x - 90.0) - 340.0)
    dy_b = max(0.0, abs(y) - 220.0)
    basin_mask = _smoothstep(0.0, 320.0, math.hypot(dx_b, dy_b))
    if basin_mask <= 1e-4:
        return 0.0
    # Carve a natural river valley along the winding creek so the river flows in low ground.
    creek_mask = _smoothstep(45.0, 240.0, abs(x - _creek_x(y)))
    # Multi-frequency smooth rolling hills + ridge lines + occasional steep knolls/buttes.
    h1 = 0.5 + 0.5 * math.sin(x * 0.0021 + 0.4) * math.cos(y * 0.0024 - 0.3)
    h2 = 0.5 + 0.5 * math.sin((x * 0.0041 + y * 0.0033) + 1.1)
    h3 = 0.5 + 0.5 * math.cos((x * 0.0055 - y * 0.0062) - 0.7)
    h4 = 0.5 + 0.5 * math.sin(x * 0.0095 + 0.8) * math.sin(y * 0.0088 - 1.2)
    base = 44.0 * h1 + 32.0 * h2 + 18.0 * h3 + 9.0 * h4
    # Prominent named ridge peaks (North Wind Ridge, East Twin Buttes, South Highland, West Mesa).
    peaks = (
        (380.0, 960.0, 420.0, 260.0, 62.0),     # North Wind-Farm Ridge
        (-620.0, 1280.0, 520.0, 340.0, 78.0),   # North-West Highland
        (1320.0, 220.0, 420.0, 340.0, 72.0),    # East North Butte (off Runway 09)
        (1450.0, -520.0, 460.0, 360.0, 82.0),   # East South Butte (canyon between!)
        (320.0, -1120.0, 560.0, 320.0, 74.0),   # South Ridge
        (-1380.0, -680.0, 520.0, 420.0, 88.0),  # South-West Foothill
        (-1480.0, 560.0, 540.0, 380.0, 84.0),   # West Mesa
        (2150.0, 1250.0, 620.0, 480.0, 96.0),   # Far North-East Ridge
        (2100.0, -1480.0, 640.0, 480.0, 94.0),  # Far South-East Ridge
        (-2150.0, -1550.0, 660.0, 520.0, 98.0), # Far South-West Massif
        (-2050.0, 1650.0, 640.0, 480.0, 96.0),  # Far North-West Massif
    )
    ridge_add = 0.0
    for px, py, rx, ry, ph in peaks:
        d2 = ((x - px) / rx) ** 2 + ((y - py) / ry) ** 2
        if d2 < 4.5:
            ridge_add += ph * math.exp(-d2 * 1.15)
    # Gently climb toward the outer valley walls beyond 2.4 km.
    r_outer = math.hypot(x - 75.0, y)
    rim_boost = 68.0 * _smoothstep(2200.0, 3300.0, r_outer)
    # Taper cleanly back to 0 at edge of terrain mesh (3350..3600 m) to blend into pastures/mountains.
    edge_fade = 1.0 - _smoothstep(3250.0, 3550.0, max(abs(x), abs(y)))
    return max(0.0, (base + ridge_add + rim_boost) * basin_mask * creek_mask * edge_fade)


def _height_to_normal(height, strength=2.2):
    import numpy as np
    gx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * (0.5 * strength)
    gy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * (0.5 * strength)
    nz = np.ones_like(height)
    inv = 1.0 / np.sqrt(gx * gx + gy * gy + nz * nz)
    rgb = np.stack((-gx * inv * 0.5 + 0.5, gy * inv * 0.5 + 0.5, nz * inv * 0.5 + 0.5), axis=-1)
    return np.clip(rgb * 255.0, 0, 255).astype("uint8")


def _fbm(rng, size, octaves):
    import numpy as np
    from PIL import Image
    out = np.zeros((size[1], size[0]), dtype="float32")
    total = 0.0
    for cells, weight in octaves:
        low = Image.fromarray(rng.integers(0, 256, (cells[1], cells[0]), dtype="uint8"))
        out += weight * (np.asarray(low.resize(size, Image.Resampling.BICUBIC), dtype="float32") / 255.0)
        total += weight
    return out / max(total, 1e-6)


def _woodlot_zones():
    """Forest woodlot centers (cx, cy, rx, ry) distributed across the full +-2800 m hilly valley."""
    return (
        # Near airfield & mid-valley woodlots
        (-160, 145, 110, 62), (95, 155, 115, 58), (345, 140, 105, 65),
        (-185, -140, 115, 68), (85, -145, 125, 62), (355, -155, 120, 72),
        (-480, 95, 155, 95), (-490, -165, 150, 95), (585, 65, 165, 105),
        (560, -245, 160, 100), (45, 430, 190, 115), (-290, 415, 175, 105),
        (460, 445, 185, 115), (40, -465, 200, 115), (445, -495, 185, 115),
        (-590, 420, 190, 120), (-640, -460, 195, 125), (780, -35, 180, 130),
        # Outer hills & ridge forests (1000..2600 m!)
        (380, 960, 340, 210), (-620, 1280, 380, 240), (1320, 220, 320, 240),
        (1450, -520, 340, 250), (320, -1120, 380, 220), (-1380, -680, 360, 260),
        (-1480, 560, 360, 240), (1180, 1150, 340, 240), (-1180, 1480, 340, 240),
        (1250, -1350, 350, 240), (-1250, -1450, 360, 250), (2150, 1250, 420, 280),
        (2100, -1480, 420, 280), (-2150, -1550, 420, 300), (-2050, 1650, 420, 280),
        (2250, 120, 360, 260), (-2300, -40, 360, 260), (60, 1850, 400, 260),
        (-80, -1950, 400, 260), (1950, 2100, 360, 260), (-1900, 2250, 360, 260),
        (2050, -2250, 360, 260), (-2050, -2300, 360, 260),
    )


def textures(folder):
    import numpy as np
    from PIL import Image, ImageDraw

    rng = np.random.default_rng(731)

    # 1. Airfield near-field texture (4096 x 2730, ~5.33 px/m over [-300,468] x [-256,256]).
    size = (4096, 2730)
    sx = size[0] / 768.0
    sy = size[1] / 512.0

    def px(x, y):
        return round((x + 300.0) * sx), round((256.0 - y) * sy)

    image = Image.new("RGB", size, (96, 122, 64))
    rough = Image.new("L", size, 238)
    draw = ImageDraw.Draw(image)
    rdraw = ImageDraw.Draw(rough)

    def rect(x0, y0, x1, y1, color, rval=None):
        box = [px(x0, y1), px(x1, y0)]
        draw.rectangle(box, fill=color)
        if rval is not None:
            rdraw.rectangle(box, fill=rval)

    def line(points, color, width, rval=None):
        pts = [px(x, y) for x, y in points]
        w = max(1, round(width * sx))
        draw.line(pts, fill=color, width=w)
        if rval is not None:
            rdraw.line(pts, fill=rval, width=w)

    pasture = [(104, 124, 62), (118, 132, 66), (138, 134, 74), (84, 108, 58), (146, 139, 82), (95, 117, 68)]
    for row in range(-4, 5):
        for col in range(-4, 7):
            x, y = col * 86 + (row % 2) * 19, row * 63
            color = pasture[(3 * col + row) % len(pasture)]
            rect(x, y, x + 83, y + 60, color)
            stripe = tuple(max(0, c - 8) for c in color)
            for i in range(2, 60, 3):
                line([(x + 1, y + i), (x + 82, y + i)], stripe, 0.40)

    for x0, y0, x1, y1 in (
        (-295, 76, 465, 250), (-295, -250, 465, -62), (-295, -62, -62, 76), (275, -62, 465, 76)
    ):
        rect(x0, y0, x1, y1, (68, 86, 48))

    # Mowed airfield grass infield.
    rect(-36, -28, 250, 34, (90, 122, 62), 232)
    for x in range(-34, 248, 7):
        rect(x, -27, x + 3.5, 33, (98, 131, 68))

    # County road + airport access road.
    road = [(-300, 62), (-80, 56), (30, 58), (85, 68), (170, 72), (290, 52), (468, 44)]
    line(road, (108, 104, 84), 8.2, 225)
    line(road, (74, 76, 75), 6.2, 185)
    for i in range(len(road) - 1):
        x0, y0 = road[i]
        x1, y1 = road[i + 1]
        dist = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, int(dist / 9))
        for k in range(0, steps, 2):
            t0, t1 = k / steps, min(1.0, (k + 0.9) / steps)
            line([(x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0),
                  (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)], (214, 198, 128), 0.16)

    # Concrete aprons, hangar pads, and taxiways.
    line([(52, 58), (52, 30), (30, 16), (30, 6)], (92, 95, 92), 6.0, 195)
    line([(145, 6), (145, -24), (156, -34)], (92, 95, 92), 5.0, 195)
    rect(8, 12, 96, 48, (148, 146, 136), 205)
    rect(134, -56, 192, -24, (144, 142, 134), 205)
    for x in range(10, 96, 6):
        line([(x, 12), (x, 48)], (126, 124, 116), 0.10)
    for y in range(14, 48, 6):
        line([(8, y), (96, y)], (126, 124, 116), 0.10)
    line([(30, 4), (30, 16), (48, 22), (82, 22)], (224, 194, 86), 0.22)
    line([(145, -4), (145, -36), (160, -36)], (224, 194, 86), 0.22)

    # Paved asphalt runway with weathered shoulders, tire rubber marks, and threshold markings.
    rect(-16, -7.2, 227, 7.2, (95, 98, 86), 220)
    rect(-14, -6.0, 225, 6.0, (56, 60, 62), 178)
    for x0 in (12, 192):
        for dy in (-1.6, -0.9, 0.9, 1.6):
            line([(x0, dy), (x0 + 18, dy)], (42, 44, 46), 0.45, 165)
    for side in (-1, 1):
        line([(-13, side * 5.65), (224, side * 5.65)], (220, 216, 194), 0.18)
        for y in (1.25, 2.15, 3.05, 3.95, 4.85):
            for start in (-12, 216):
                rect(start, side * y - 0.17, start + 6, side * y + 0.17, (232, 228, 210))
    for x in range(10, 204, 10):
        rect(x, -0.14, x + 4.5, 0.14, (226, 223, 206))
    for start in (24, 178):
        for side in (-1, 1):
            rect(start, side * 2.5 - 0.65, start + 9, side * 2.5 + 0.65, (230, 226, 208))
    draw.ellipse([px(204.2, 2.8), px(209.8, -2.8)], outline=(232, 204, 108), width=3)
    line([(205.6, -1.4), (208.4, 1.4)], (238, 232, 208), 0.34)
    line([(205.6, 1.4), (208.4, -1.4)], (238, 232, 208), 0.34)

    creek_pts = [(_creek_x(y), y) for y in range(-260, 265, 8)]
    line(creek_pts, (78, 96, 58), 16.0, 235)
    line(creek_pts, (148, 138, 110), 10.5, 220)
    line(creek_pts, (58, 96, 114), 7.5, 38)

    tex_arr = np.asarray(image, dtype="float32")
    n_broad = _fbm(rng, size, [((48, 32), 0.6), ((180, 120), 0.3), ((512, 340), 0.1)])
    n_fine = rng.normal(0.0, 1.0, (size[1], size[0])).astype("float32")
    grain = (n_broad - 0.5) * 24.0 + n_fine * 4.0
    Image.fromarray(np.clip(tex_arr + grain[:, :, None], 0, 255).astype("uint8")).save(
        folder / "airfield.jpg", quality=92)
    h_air = n_broad * 0.7 + np.clip(n_fine * 0.12 + 0.5, 0, 1) * 0.3
    Image.fromarray(_height_to_normal(h_air, strength=2.6)).save(folder / "airfield_n.jpg", quality=88)
    rough.save(folder / "airfield_r.jpg", quality=88)

    # 2. Expanded 7.6 x 7.6 km Valley + Rolling Hills Texture (4096 x 4096 over [-WORLD_HALF, WORLD_HALF]^2).
    fsize = (4096, 4096)
    far = Image.new("RGB", fsize, (84, 106, 58))
    frough = Image.new("L", fsize, 238)
    brush = ImageDraw.Draw(far)
    frbrush = ImageDraw.Draw(frough)
    parcels = random.Random(84)

    def fpx(x, y):
        return round((x + WORLD_HALF) * (fsize[0] / (2.0 * WORLD_HALF))), round((WORLD_HALF - y) * (fsize[1] / (2.0 * WORLD_HALF)))

    for y in range(-64, fsize[1], 84):
        offset = parcels.randrange(96)
        for x in range(-120 + offset, fsize[0], 124):
            color = parcels.choice(pasture)
            brush.rectangle((x + 2, y + 2, x + 120, y + 80), fill=color)
            stripe = tuple(max(0, c - 7) for c in color)
            for k in range(8, 80, 7):
                brush.line((x + 2, y + k, x + 120, y + k), fill=stripe, width=1)

    # Forest floor patches under all woodlots and forested ridges.
    for cx, cy, rx, ry in _woodlot_zones():
        p0, p1 = fpx(cx - rx, cy + ry), fpx(cx + rx, cy - ry)
        brush.ellipse([p0, p1], fill=(58, 78, 44))

    # Town street grids (North Village, South-West Hamlet, East Valley Town, North-West Mining Town).
    road_segments = [
        # North Village
        [(140, 180), (450, 180)], [(140, 240), (450, 240)], [(140, 300), (450, 300)],
        [(160, 65), (160, 330)], [(245, 65), (245, 330)], [(330, 65), (330, 330)], [(415, 65), (415, 330)],
        # South-West Hamlet
        [(-390, -140), (-110, -140)], [(-390, -210), (-110, -210)], [(-390, -280), (-110, -280)],
        [(-360, -100), (-360, -310)], [(-260, -100), (-260, -310)], [(-160, -100), (-160, -310)],
        # East Valley Town (~900..1250 m east, nestled south of North Butte)
        [(820, -120), (1180, -120)], [(820, -200), (1180, -200)], [(820, -280), (1180, -280)],
        [(860, -90), (860, -310)], [(980, -90), (980, -310)], [(1100, -90), (1100, -310)],
        # North-East Foothill Village (~900..1250 m, y=580..800 m)
        [(820, 600), (1180, 600)], [(820, 690), (1180, 690)], [(820, 780), (1180, 780)],
        [(860, 560), (860, 810)], [(990, 560), (990, 810)], [(1120, 560), (1120, 810)],
    ]
    for seg in road_segments:
        pts = [fpx(x, y) for x, y in seg]
        brush.line(pts, fill=(84, 86, 84), width=5)
        frbrush.line(pts, fill=190, width=5)

    # Regional valley highways crisscrossing the 7.6 km map.
    for n in range(-4, 5):
        if n == 0:
            continue
        pts = [fpx(xm, n * 760 + 135 * math.sin(xm / 520 + n)) for xm in range(-3800, 3840, 60)]
        brush.line(pts, fill=(116, 112, 92), width=6)
        brush.line(pts, fill=(78, 80, 80), width=4)
        frbrush.line(pts, fill=188, width=4)
    for xm_base in (-1550, 1020, 2150):
        pts = [fpx(xm_base + 110 * math.cos(ym / 640), ym) for ym in range(-3800, 3840, 60)]
        brush.line(pts, fill=(116, 112, 92), width=6)
        brush.line(pts, fill=(78, 80, 80), width=4)
        frbrush.line(pts, fill=188, width=4)

    # Shimmering winding valley river across the full 7.6 km valley.
    creek_far = [fpx(_creek_x(ym), ym) for ym in range(-3800, 3840, 30)]
    brush.line(creek_far, fill=(66, 90, 52), width=24)
    brush.line(creek_far, fill=(142, 132, 106), width=14)
    brush.line(creek_far, fill=(52, 92, 118), width=10)
    frbrush.line(creek_far, fill=34, width=10)

    # Elevation-tinted rocky outcrops on the steepest hilltops (computed on a coarse 256x256 map).
    h_grid = np.zeros((256, 256), dtype="float32")
    for gy in range(256):
        ym = WORLD_HALF - (gy + 0.5) * (2.0 * WORLD_HALF / 256.0)
        for gx in range(256):
            xm = -WORLD_HALF + (gx + 0.5) * (2.0 * WORLD_HALF / 256.0)
            h_grid[gy, gx] = terrain_z(xm, ym)
    h_full = np.asarray(Image.fromarray(h_grid).resize(fsize, Image.Resampling.BILINEAR), dtype="float32")
    n_far = _fbm(rng, fsize, [((64, 64), 0.55), ((256, 256), 0.30), ((640, 640), 0.15)])
    far_arr = np.asarray(far, dtype="float32") + (n_far - 0.5)[:, :, None] * 22.0
    # Blend lush hillside pine-moss (30..85 m) and alpine grey rock outcrops (> 95 m) onto the hill crests!
    hill_tint = np.clip((h_full - 25.0) / 60.0, 0.0, 1.0)[:, :, None]
    rock_tint = np.clip((h_full - 92.0) / 55.0, 0.0, 0.80)[:, :, None]
    far_arr = far_arr * (1.0 - 0.42 * hill_tint) + np.array([62, 86, 48], dtype="float32") * (0.42 * hill_tint)
    far_arr = far_arr * (1.0 - rock_tint) + np.array([118, 122, 124], dtype="float32") * rock_tint
    Image.fromarray(np.clip(far_arr, 0, 255).astype("uint8")).save(folder / "farmland.jpg", quality=90)
    Image.fromarray(_height_to_normal(n_far + h_full * 0.0025, strength=2.4)).save(folder / "farmland_n.jpg", quality=86)
    frough.save(folder / "farmland_r.jpg", quality=86)

    # 3. Concrete helipad (1024 x 1024).
    psize = (1024, 1024)
    pad = Image.new("RGB", psize, (104, 108, 104))
    d = ImageDraw.Draw(pad)
    for g in (256, 512, 768):
        d.line([(g, 0), (g, 1024)], fill=(82, 85, 82), width=4)
        d.line([(0, g), (1024, g)], fill=(82, 85, 82), width=4)
    d.rectangle((28, 28, 995, 995), outline=(230, 202, 104), width=14)
    d.ellipse((124, 124, 900, 900), outline=(236, 232, 210), width=20)
    for x in (346, 616):
        d.rectangle((x, 312, x + 62, 712), fill=(238, 234, 216))
    d.rectangle((370, 482, 654, 542), fill=(238, 234, 216))
    n_pad = _fbm(rng, psize, [((32, 32), 0.4), ((128, 128), 0.4), ((384, 384), 0.2)])
    p_arr = np.asarray(pad, dtype="float32") + (n_pad - 0.5)[:, :, None] * 18.0 + rng.normal(0, 3.5, (1024, 1024, 1))
    Image.fromarray(np.clip(p_arr, 0, 255).astype("uint8")).save(folder / "helipad.jpg", quality=93)
    Image.fromarray(_height_to_normal(n_pad, strength=2.4)).save(folder / "helipad_n.jpg", quality=88)

    # 4. Outer Alpine Mountain Range Texture (2048 x 512: bottom=forested foothills -> rock -> snow peaks).
    msize = (2048, 512)
    u_v = np.linspace(0.0, 1.0, msize[1], dtype="float32")[:, None]
    elev = 1.0 - u_v
    n_m = _fbm(rng, msize, [((24, 8), 0.45), ((96, 24), 0.32), ((320, 80), 0.23)])
    n_ridge = _fbm(rng, msize, [((64, 16), 0.6), ((256, 64), 0.4)])
    e_var = np.clip(elev + (n_m - 0.5) * 0.24, 0.0, 1.0)
    forest = np.array([58, 84, 50], dtype="float32")
    rock = np.array([108, 114, 118], dtype="float32")
    snow = np.array([234, 238, 244], dtype="float32")
    t_rock = np.clip((e_var - 0.32) / 0.24, 0.0, 1.0)[:, :, None]
    t_snow = np.clip((e_var - 0.66) / 0.16, 0.0, 1.0)[:, :, None]
    col = forest * (1 - t_rock) + rock * t_rock
    col = col * (1 - t_snow) + snow * t_snow + (n_ridge[:, :, None] - 0.5) * 34.0
    haze = np.array([162, 184, 206], dtype="float32")
    haze_amt = (0.20 + 0.16 * elev)[:, :, None]
    col = col * (1.0 - haze_amt) + haze * haze_amt
    Image.fromarray(np.clip(col, 0, 255).astype("uint8")).save(folder / "mountains.jpg", quality=92)
    Image.fromarray(_height_to_normal(n_m * 0.6 + n_ridge * 0.4, strength=3.8)).save(folder / "mountains_n.jpg", quality=88)

    # 5. PBR Foliage & Bark textures (512 x 512 each).
    _make_foliage_textures(folder, rng)

    # 6. 4x4 PBR Architectural Atlas (2048 x 2048) + Reflective Glass.
    _make_arch_atlas(folder, rng)

    # 7. High-res Sky Dome (3072 x 768).
    ssize = (3072, 768)
    el_row = np.linspace(1.0, 0.0, ssize[1], dtype="float32")[:, None]
    az_col = np.linspace(0.0, math.tau, ssize[0], dtype="float32")[None, :]
    zenith = np.array([58, 116, 188], dtype="float32")
    mid = np.array([124, 170, 218], dtype="float32")
    horiz = np.array([216, 224, 230], dtype="float32")
    sky = zenith * el_row[:, :, None] + mid * (1.0 - el_row[:, :, None])
    h_mix = np.clip((1.0 - el_row) ** 3.2, 0.0, 1.0)[:, :, None]
    sky = sky * (1.0 - h_mix) + horiz * h_mix

    sun_az = math.atan2(-0.35, 0.5) % math.tau
    sun_el = math.atan2(1.0, math.hypot(0.5, 0.35)) / (math.pi * 0.5)
    d_az = np.minimum(np.abs(az_col - sun_az), math.tau - np.abs(az_col - sun_az))
    sun_dist = np.sqrt((d_az * 0.65) ** 2 + (el_row - sun_el) ** 2)
    sun_glow = np.exp(-sun_dist * 7.5)[:, :, None] * np.array([75, 58, 32], dtype="float32")
    sun_disc = np.exp(-((sun_dist / 0.045) ** 2))[:, :, None] * np.array([120, 112, 92], dtype="float32")
    sky = np.clip(sky + sun_glow + sun_disc, 0, 255)

    c1 = _fbm(rng, ssize, [((16, 6), 0.52), ((48, 16), 0.28), ((144, 48), 0.14), ((360, 120), 0.06)])
    for i in range(64):
        b = i / 64.0
        c1[:, i] = b * c1[:, i] + (1.0 - b) * c1[:, -1 - i]
    c_top = np.roll(c1, -8, axis=0)
    shade = np.clip((c1 - c_top) * 5.0 + 0.62, 0.25, 1.0)[:, :, None]
    opacity = np.clip((c1 - 0.48) * 4.5, 0.0, 0.94) * np.minimum(1.0, el_row * 8.5) * np.minimum(1.0, (1.05 - el_row) * 3.0)
    cloud_col = np.array([172, 184, 202], dtype="float32") * (1.0 - shade) + np.array([250, 248, 242], dtype="float32") * shade
    sky = sky * (1.0 - opacity[:, :, None]) + cloud_col * opacity[:, :, None]
    Image.fromarray(np.clip(sky, 0, 255).astype("uint8")).save(folder / "clouds.jpg", quality=92)


def _make_foliage_textures(folder, rng):
    import numpy as np
    from PIL import Image

    sz = (512, 512)
    b_vert = _fbm(rng, sz, [((64, 8), 0.55), ((128, 16), 0.30), ((256, 32), 0.15)])
    b_fine = _fbm(rng, sz, [((128, 64), 0.5), ((256, 128), 0.5)])
    bark_h = b_vert * 0.72 + b_fine * 0.28
    bark_col = np.array([84, 66, 46], dtype="float32") + (bark_h[:, :, None] - 0.5) * np.array([58, 48, 36])
    Image.fromarray(np.clip(bark_col, 24, 155).astype("uint8")).save(folder / "bark.jpg", quality=90)
    Image.fromarray(_height_to_normal(bark_h, strength=4.5)).save(folder / "bark_n.jpg", quality=88)

    p_clump = _fbm(rng, sz, [((24, 24), 0.35), ((64, 64), 0.35), ((160, 160), 0.30)])
    p_needles = _fbm(rng, sz, [((128, 64), 0.5), ((256, 128), 0.5)])
    pine_h = p_clump * 0.6 + p_needles * 0.4
    dark_pine = np.array([26, 46, 26], dtype="float32")
    mid_pine = np.array([48, 82, 42], dtype="float32")
    lit_pine = np.array([82, 118, 58], dtype="float32")
    t1 = np.clip((pine_h - 0.25) / 0.35, 0.0, 1.0)[:, :, None]
    t2 = np.clip((pine_h - 0.58) / 0.28, 0.0, 1.0)[:, :, None]
    pine_col = (dark_pine * (1 - t1) + mid_pine * t1) * (1 - t2) + lit_pine * t2
    Image.fromarray(np.clip(pine_col, 16, 185).astype("uint8")).save(folder / "pine.jpg", quality=91)
    Image.fromarray(_height_to_normal(pine_h, strength=4.2)).save(folder / "pine_n.jpg", quality=88)

    l_base = _fbm(rng, sz, [((28, 28), 0.38), ((72, 72), 0.34), ((180, 180), 0.28)])
    leaves_img = np.zeros((512, 512, 3), dtype="float32")
    palettes = (
        (0, 0, np.array([34, 58, 26]), np.array([92, 130, 56])),
        (1, 0, np.array([46, 76, 30]), np.array([122, 158, 64])),
        (0, 1, np.array([42, 64, 34]), np.array([106, 128, 64])),
        (1, 1, np.array([112, 62, 24]), np.array([212, 148, 48])),
    )
    for tx, ty, c_lo, c_hi in palettes:
        sub = l_base[ty * 256:(ty + 1) * 256, tx * 256:(tx + 1) * 256]
        t = np.clip((sub - 0.24) / 0.52, 0.0, 1.0)[:, :, None]
        leaves_img[ty * 256:(ty + 1) * 256, tx * 256:(tx + 1) * 256] = c_lo * (1 - t) + c_hi * t
    Image.fromarray(np.clip(leaves_img, 18, 235).astype("uint8")).save(folder / "leaves.jpg", quality=91)
    Image.fromarray(_height_to_normal(l_base, strength=4.0)).save(folder / "leaves_n.jpg", quality=88)


def _make_arch_atlas(folder, rng):
    """Build a 4x4 (2048x2048) PBR architectural atlas (albedo, normal, roughness) + glossy glass."""
    import numpy as np
    from PIL import Image, ImageDraw

    T = 512
    atlas = Image.new("RGB", (4 * T, 4 * T), (160, 160, 160))
    rough = Image.new("L", (4 * T, 4 * T), 210)
    height = np.full((4 * T, 4 * T), 0.5, dtype="float32")
    rdraw = ImageDraw.Draw(rough)

    def tile_box(col, row):
        return col * T, row * T

    def put_h(col, row, arr):
        x0, y0 = tile_box(col, row)
        height[y0:y0 + T, x0:x0 + T] = arr

    n_tile = _fbm(rng, (T, T), [((16, 16), 0.45), ((64, 64), 0.35), ((192, 192), 0.20)])
    yy, xx = np.mgrid[0:T, 0:T].astype("float32")

    # (0,0) Corrugated metal hangar wall.
    x0, y0 = tile_box(0, 0)
    rib = 0.5 + 0.5 * np.sin(xx * (math.tau / 16.0))
    col_arr = np.array([176, 180, 174], dtype="float32") + (rib[:, :, None] - 0.5) * 24 + (n_tile[:, :, None] - 0.5) * 14
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=150)
    put_h(0, 0, 0.35 + 0.5 * rib + 0.15 * n_tile)

    # (1,0) Hangar horizontal ribbed steel door.
    x0, y0 = tile_box(1, 0)
    hrib = 0.5 + 0.5 * np.sin(yy * (math.tau / 28.0))
    col_arr = np.array([76, 86, 92], dtype="float32") + (hrib[:, :, None] - 0.5) * 26 + (n_tile[:, :, None] - 0.5) * 10
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=142)
    put_h(1, 0, 0.3 + 0.55 * hrib + 0.15 * n_tile)

    # (2,0) Standing-seam slate metal roof.
    x0, y0 = tile_box(2, 0)
    seam = ((xx % 32) < 4).astype("float32")
    col_arr = np.array([86, 102, 110], dtype="float32") - seam[:, :, None] * 20 + (n_tile[:, :, None] - 0.5) * 14
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=155)
    put_h(2, 0, 0.4 + 0.45 * seam + 0.15 * n_tile)

    # (3,0) Red barn wood siding.
    x0, y0 = tile_box(3, 0)
    plank = ((xx % 24) < 3).astype("float32")
    col_arr = np.array([148, 56, 44], dtype="float32") - plank[:, :, None] * 28 + (n_tile[:, :, None] - 0.5) * 20
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=222)
    put_h(3, 0, 0.65 - 0.45 * plank + 0.15 * n_tile)

    # (0,1) Cream clapboard house siding.
    x0, y0 = tile_box(0, 1)
    lap = (yy % 24) / 24.0
    col_arr = np.array([218, 212, 194], dtype="float32") + (lap[:, :, None] - 0.5) * 22 + (n_tile[:, :, None] - 0.5) * 12
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=215)
    put_h(0, 1, 0.25 + 0.6 * lap + 0.1 * n_tile)

    # (1,1) Warm red brick wall.
    x0, y0 = tile_box(1, 1)
    row_i = (yy // 16).astype("int32")
    brick_x = ((xx + (row_i % 2) * 24) % 48)
    mortar = ((yy % 16) < 2.5) | (brick_x < 2.5)
    col_arr = np.where(
        mortar[:, :, None],
        np.array([178, 174, 166], dtype="float32"),
        np.array([154, 82, 64], dtype="float32") + (n_tile[:, :, None] - 0.5) * 28,
    )
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=228)
    put_h(1, 1, np.where(mortar, 0.25, 0.72) + (n_tile - 0.5) * 0.15)

    # (2,1) Terracotta/brown roof shingles.
    x0, y0 = tile_box(2, 1)
    srow = (yy // 20).astype("int32")
    sgap = ((yy % 20) < 3) | (((xx + (srow % 2) * 18) % 36) < 2)
    col_arr = np.where(
        sgap[:, :, None],
        np.array([72, 52, 42], dtype="float32"),
        np.array([126, 78, 56], dtype="float32") + (n_tile[:, :, None] - 0.5) * 24,
    )
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=225)
    put_h(2, 1, np.where(sgap, 0.25, 0.65 + 0.15 * ((yy % 20) / 20.0)))

    # (3,1) Architectural concrete.
    x0, y0 = tile_box(3, 1)
    seam_c = ((yy % 64) < 3) | ((xx % 64) < 3)
    col_arr = np.array([170, 172, 168], dtype="float32") - seam_c[:, :, None] * 18 + (n_tile[:, :, None] - 0.5) * 18
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=215)
    put_h(3, 1, np.where(seam_c, 0.30, 0.55) + (n_tile - 0.5) * 0.25)

    # (0,2) Timber log/wood siding.
    x0, y0 = tile_box(0, 2)
    log_h = 0.5 + 0.5 * np.sin(yy * (math.tau / 22.0))
    col_arr = np.array([154, 118, 82], dtype="float32") + (log_h[:, :, None] - 0.5) * 28 + (n_tile[:, :, None] - 0.5) * 16
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=218)
    put_h(0, 2, 0.25 + 0.6 * log_h + 0.1 * n_tile)

    # (1,2) Sage/blue-grey house siding.
    x0, y0 = tile_box(1, 2)
    col_arr = np.array([148, 166, 162], dtype="float32") + (lap[:, :, None] - 0.5) * 20 + (n_tile[:, :, None] - 0.5) * 12
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=215)
    put_h(1, 2, 0.25 + 0.6 * lap + 0.1 * n_tile)

    # (2,2) Dark charcoal roof shingles.
    x0, y0 = tile_box(2, 2)
    col_arr = np.where(
        sgap[:, :, None],
        np.array([44, 48, 54], dtype="float32"),
        np.array([70, 76, 84], dtype="float32") + (n_tile[:, :, None] - 0.5) * 18,
    )
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=220)
    put_h(2, 2, np.where(sgap, 0.25, 0.65 + 0.15 * ((yy % 20) / 20.0)))

    # (3,2) Aviation red/white checkerboard.
    x0, y0 = tile_box(3, 2)
    chk = (((xx // 64).astype("int32") + (yy // 64).astype("int32")) % 2) == 0
    col_arr = np.where(chk[:, :, None], np.array([216, 68, 46], dtype="float32"), np.array([238, 236, 228], dtype="float32"))
    col_arr += (n_tile[:, :, None] - 0.5) * 10
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=145)
    put_h(3, 2, 0.5 + (n_tile - 0.5) * 0.15)

    # (0,3) Painted white steel (wind turbines, silos, aircraft, tanks).
    x0, y0 = tile_box(0, 3)
    band = ((yy % 64) < 3).astype("float32")
    col_arr = np.array([228, 232, 234], dtype="float32") - band[:, :, None] * 14 + (n_tile[:, :, None] - 0.5) * 8
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=115)
    put_h(0, 3, 0.55 - 0.25 * band + (n_tile - 0.5) * 0.1)

    # (1,3) Dark structural steel / pylons / bridge girders / chassis.
    x0, y0 = tile_box(1, 3)
    col_arr = np.array([58, 64, 70], dtype="float32") + (n_tile[:, :, None] - 0.5) * 14
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=155)
    put_h(1, 3, 0.5 + (n_tile - 0.5) * 0.15)

    # (2,3) Warm ochre stucco / commercial wall.
    x0, y0 = tile_box(2, 3)
    col_arr = np.array([204, 178, 134], dtype="float32") + (n_tile[:, :, None] - 0.5) * 20
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=226)
    put_h(2, 3, 0.5 + (n_tile - 0.5) * 0.35)

    # (3,3) Aviation safety orange / shipping containers / industrial accents.
    x0, y0 = tile_box(3, 3)
    col_arr = np.array([224, 118, 34], dtype="float32") + (n_tile[:, :, None] - 0.5) * 14
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=130)
    put_h(3, 3, 0.5 + (n_tile - 0.5) * 0.12)

    atlas.save(folder / "arch_atlas.jpg", quality=92)
    Image.fromarray(_height_to_normal(height, strength=3.0)).save(folder / "arch_atlas_n.jpg", quality=88)
    rough.save(folder / "arch_atlas_r.jpg", quality=88)

    # Glossy blue-tinted sky-reflecting glass & photovoltaic solar cells.
    g = np.zeros((128, 128, 3), dtype="float32")
    gy = np.linspace(0.0, 1.0, 128, dtype="float32")[:, None]
    g[:, :] = np.array([62, 108, 152]) * (1.0 - gy[:, :, None]) + np.array([34, 58, 92]) * gy[:, :, None]
    g[:5, :] = g[-5:, :] = g[:, :5] = g[:, -5:] = np.array([44, 50, 56])
    g[62:66, :] = g[:, 62:66] = np.array([56, 64, 72])
    Image.fromarray(np.clip(g, 0, 255).astype("uint8")).save(folder / "glass.jpg", quality=92)


def surface_meshes(folder):
    with (folder / "surfaces.mtl").open("w") as mtl:
        for tex in ("airfield", "farmland", "helipad", "clouds"):
            mtl.write(f"newmtl {tex}\nKa 0.85 0.85 0.85\nKd 1 1 1\nKs 0 0 0\nmap_Kd {tex}.jpg\n")

    def plane(name, xmin, xmax, ymin, ymax, z):
        texture = "airfield" if name == "ground" else "helipad"
        (folder / (name + ".obj")).write_text(
            f"mtllib surfaces.mtl\no {name}\nusemtl {texture}\n"
            f"v {xmin} {ymin} {z}\nv {xmax} {ymin} {z}\nv {xmax} {ymax} {z}\nv {xmin} {ymax} {z}\n"
            "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\nf 1/1/1 3/3/1 4/4/1\n"
        )

    plane("ground", -300, 468, -256, 256, 0.001)
    plane("pad", -3, 3, -3, 3, 0.006)

    # Four non-overlapping quads span [-WORLD_HALF, WORLD_HALF]^2 around the airfield.
    W = int(WORLD_HALF)
    with (folder / "pastures.obj").open("w") as obj:
        obj.write("mtllib surfaces.mtl\no pastures\nusemtl farmland\nvn 0 0 1\n")
        for i, (w, e, s, n) in enumerate([
            (-W, W, -W, -256), (-W, W, 256, W),
            (-W, -300, -256, 256), (468, W, -256, 256),
        ]):
            for x, y in ((w, s), (e, s), (e, n), (w, n)):
                obj.write(f"v {x} {y} .001\nvt {(x + WORLD_HALF) / (2 * WORLD_HALF):.7f} {(y + WORLD_HALF) / (2 * WORLD_HALF):.7f}\n")
            ids = [4 * i + j for j in (1, 2, 3, 4)]
            obj.write("f " + " ".join(f"{j}/{j}/1" for j in ids) + "\n")

    # Expanded sky dome (r = 8200 m) encloses the entire 7.6 km valley and outer snow-capped mountains.
    vertices, faces = [], []
    segments, rings = 72, 18
    for j in range(rings + 1):
        el = -0.08 + (math.pi / 2 + 0.08) * j / rings
        for i in range(segments + 1):
            az = 2 * math.pi * i / segments
            x, y, z = math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)
            vertices.extend((
                f"v {75 + 8200 * x:.1f} {8200 * y:.1f} {8200 * z:.1f}",
                f"vt {i / segments:.5f} {j / rings:.5f}",
                f"vn {-x:.5f} {-y:.5f} {-z:.5f}",
            ))
            if j and i:
                a = j * (segments + 1) + i + 1
                corners = (a, a - segments - 1, a - segments - 2, a - 1)
                faces.append("f " + " ".join(f"{k}/{k}/{k}" for k in corners))
    (folder / "sky.obj").write_text("mtllib surfaces.mtl\no sky\nusemtl clouds\n" + "\n".join(vertices + faces) + "\n")


class MeshBuilder:
    """Fast batched UV-mapped OBJ writer for thousands of trees or buildings in 1 draw call."""
    def __init__(self, name):
        self.name = name
        self.v = []
        self.vt = []
        self.vn = []
        self.f = []

    def add_tri(self, p0, p1, p2, uv0, uv1, uv2, n0=None, n1=None, n2=None):
        if n0 is None:
            ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            L = math.hypot(nx, ny, nz)
            if L < 1e-9:
                return
            n0 = n1 = n2 = (nx / L, ny / L, nz / L)
        base = len(self.v) + 1
        self.v.extend((p0, p1, p2))
        self.vt.extend((uv0, uv1, uv2))
        self.vn.extend((n0, n1, n2))
        self.f.append((base, base + 1, base + 2))

    def add_quad(self, p0, p1, p2, p3, uv0, uv1, uv2, uv3, n0=None, n1=None, n2=None, n3=None):
        if n0 is None:
            ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            L = math.hypot(nx, ny, nz)
            if L < 1e-9:
                return
            n0 = n1 = n2 = n3 = (nx / L, ny / L, nz / L)
        base = len(self.v) + 1
        self.v.extend((p0, p1, p2, p3))
        self.vt.extend((uv0, uv1, uv2, uv3))
        self.vn.extend((n0, n1, n2, n3))
        self.f.append((base, base + 1, base + 2))
        self.f.append((base, base + 2, base + 3))

    def box_tile(self, x, y, z, dx, dy, dz, tile, yaw=0.0, skip_bottom=True):
        col, row = tile
        u0, u1 = (col + 0.02) * 0.25, (col + 0.98) * 0.25
        v0, v1 = 1.0 - (row + 0.98) * 0.25, 1.0 - (row + 0.02) * 0.25
        c, s = math.cos(yaw), math.sin(yaw)
        hx, hy = dx * 0.5, dy * 0.5
        local = [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]
        b = [(x + lx * c - ly * s, y + lx * s + ly * c, z) for lx, ly in local]
        t = [(px, py, z + dz) for px, py, _ in b]
        self.add_quad(t[0], t[1], t[2], t[3], (u0, v0), (u1, v0), (u1, v1), (u0, v1))
        if not skip_bottom:
            self.add_quad(b[3], b[2], b[1], b[0], (u0, v0), (u1, v0), (u1, v1), (u0, v1))
        for i in range(4):
            j = (i + 1) % 4
            self.add_quad(b[i], b[j], t[j], t[i], (u0, v0), (u1, v0), (u1, v1), (u0, v1))

    def cylinder_tile(self, x, y, z, h, r0, r1, tile, n=12, cap=True):
        col, row = tile
        u0, u1 = (col + 0.02) * 0.25, (col + 0.98) * 0.25
        v0, v1 = 1.0 - (row + 0.98) * 0.25, 1.0 - (row + 0.02) * 0.25
        ring = [(math.cos(i * math.tau / n), math.sin(i * math.tau / n)) for i in range(n + 1)]
        for i in range(n):
            ca, sa = ring[i]
            cb, sb = ring[i + 1]
            ua = u0 + (u1 - u0) * (i / n)
            ub = u0 + (u1 - u0) * ((i + 1) / n)
            p0 = (x + r0 * ca, y + r0 * sa, z)
            p1 = (x + r0 * cb, y + r0 * sb, z)
            p2 = (x + r1 * cb, y + r1 * sb, z + h)
            p3 = (x + r1 * ca, y + r1 * sa, z + h)
            na, nb = (ca, sa, 0.15), (cb, sb, 0.15)
            if r1 > 1e-4:
                self.add_quad(p0, p1, p2, p3, (ua, v0), (ub, v0), (ub, v1), (ua, v1), na, nb, nb, na)
            else:
                self.add_tri(p0, p1, (x, y, z + h), (ua, v0), (ub, v0), ((ua + ub) * 0.5, v1), na, nb, (0, 0, 1))
        if cap and r1 > 1e-4:
            center = (x, y, z + h)
            uc, vc = (u0 + u1) * 0.5, (v0 + v1) * 0.5
            for i in range(n):
                ca, sa = ring[i]
                cb, sb = ring[i + 1]
                self.add_tri(center, (x + r1 * ca, y + r1 * sa, z + h), (x + r1 * cb, y + r1 * sb, z + h),
                             (uc, vc), (u0, v0), (u1, v0), (0, 0, 1), (0, 0, 1), (0, 0, 1))

    def write(self, folder):
        lines = [f"o {self.name}\n"]
        lines.extend(f"v {x:.2f} {y:.2f} {z:.2f}\n" for x, y, z in self.v)
        lines.extend(f"vt {u:.4f} {v:.4f}\n" for u, v in self.vt)
        lines.extend(f"vn {x:.4f} {y:.4f} {z:.4f}\n" for x, y, z in self.vn)
        lines.extend(f"f {a}/{a}/{a} {b}/{b}/{b} {c}/{c}/{c}\n" for a, b, c in self.f)
        (folder / f"{self.name}.obj").write_text("".join(lines))


def _build_rolling_terrain(folder):
    """Smooth-shaded 3D rolling hills across [-3550, 3550]^2 rising cleanly out of the flat airfield basin."""
    mesh = MeshBuilder("terrain")
    N = 160
    span = 3550.0
    step = (2.0 * span) / N
    pts = []
    for j in range(N + 1):
        y = -span + j * step
        row = []
        for i in range(N + 1):
            x = -span + i * step
            z = terrain_z(x, y)
            u = (x + WORLD_HALF) / (2.0 * WORLD_HALF)
            v = (y + WORLD_HALF) / (2.0 * WORLD_HALF)
            row.append(((x, y, z), (u, v)))
        pts.append(row)

    # Smooth vertex normals across the rolling-hills heightfield.
    norms = []
    for j in range(N + 1):
        nrow = []
        for i in range(N + 1):
            zL = pts[j][max(0, i - 1)][0][2]
            zR = pts[j][min(N, i + 1)][0][2]
            zD = pts[max(0, j - 1)][i][0][2]
            zU = pts[min(N, j + 1)][i][0][2]
            dzdx = (zR - zL) / (2.0 * step)
            dzdy = (zU - zD) / (2.0 * step)
            nx, ny, nz = -dzdx, -dzdy, 1.0
            L = math.hypot(nx, ny, nz)
            nrow.append((nx / L, ny / L, nz / L))
        norms.append(nrow)

    for j in range(N):
        for i in range(N):
            p0, uv0 = pts[j][i]
            p1, uv1 = pts[j][i + 1]
            p2, uv2 = pts[j + 1][i + 1]
            p3, uv3 = pts[j + 1][i]
            # Skip completely flat quads inside the airfield basin (avoid z-fighting with ground/pastures).
            if max(p0[2], p1[2], p2[2], p3[2]) < 0.08:
                continue
            mesh.add_quad(p0, p1, p2, p3, uv0, uv1, uv2, uv3,
                          norms[j][i], norms[j][i + 1], norms[j + 1][i + 1], norms[j + 1][i])
    mesh.write(folder)


def _build_mountains(folder):
    """Smooth-shaded outer snow-capped alpine mountain ring enclosing the 7.6 km valley."""
    hills = MeshBuilder("hills")
    seg = 240
    ranges = (
        (3450.0, 4450.0, 185.0, 105.0, 0.55, 0.2),   # inner alpine foothills
        (4350.0, 5850.0, 420.0, 235.0, 1.00, 1.7),   # outer snow-capped peaks (sky clearly visible above)
    )
    rings = 7
    for r_inner, r_outer, h_base, h_amp, v_max, phase in ranges:
        grid = []
        for j in range(rings + 1):
            t = j / rings
            prof = math.sin(min(1.0, t / 0.68) * math.pi * 0.5) if t <= 0.68 else math.cos(((t - 0.68) / 0.32) * math.pi * 0.42)
            r_ring = r_inner + (r_outer - r_inner) * t
            row_pts = []
            for i in range(seg + 1):
                a = i * math.tau / seg
                h_crest = h_base + h_amp * (
                    0.44 * math.sin(3 * a + phase)
                    + 0.27 * math.cos(7 * a - phase * 1.4)
                    + 0.19 * math.sin(13 * a + phase * 2.1)
                    + 0.10 * math.cos(23 * a)
                )
                z = -5.0 + (h_crest + 5.0) * (prof ** 1.15)
                x = 75.0 + r_ring * math.cos(a)
                y = r_ring * math.sin(a)
                u = (i / seg) * 5.0
                v = v_max * min(1.0, max(0.0, z / 560.0))
                row_pts.append(((x, y, z), (u, v)))
            grid.append(row_pts)

        normals = []
        for j in range(rings + 1):
            nrows = []
            for i in range(seg + 1):
                pL = grid[j][max(0, i - 1)][0]
                pR = grid[j][min(seg, i + 1)][0]
                pD = grid[max(0, j - 1)][i][0]
                pU = grid[min(rings, j + 1)][i][0]
                tx, ty, tz = pR[0] - pL[0], pR[1] - pL[1], pR[2] - pL[2]
                bx, by, bz = pU[0] - pD[0], pU[1] - pD[1], pU[2] - pD[2]
                nx, ny, nz = ty * bz - tz * by, tz * bx - tx * bz, tx * by - ty * bx
                if nz < 0:
                    nx, ny, nz = -nx, -ny, -nz
                L = math.hypot(nx, ny, nz) or 1.0
                nrows.append((nx / L, ny / L, nz / L))
            normals.append(nrows)

        for j in range(rings):
            for i in range(seg):
                p0, uv0 = grid[j][i]
                p1, uv1 = grid[j][i + 1]
                p2, uv2 = grid[j + 1][i + 1]
                p3, uv3 = grid[j + 1][i]
                hills.add_quad(p0, p1, p2, p3, uv0, uv1, uv2, uv3,
                               normals[j][i], normals[j][i + 1], normals[j + 1][i + 1], normals[j + 1][i])
    hills.write(folder)


def _clear_for_tree(x, y, building_boxes):
    """Ensure trees never block the runway, approach corridors, apron, roads, river, or buildings."""
    if -42 <= x <= 265 and -30 <= y <= 38:
        return False
    if 2 <= x <= 104 and 8 <= y <= 56:
        return False
    if 128 <= x <= 200 and -62 <= y <= -18:
        return False
    if abs(y - 62) < 9 and -300 <= x <= 470:
        return False
    if abs(x - _creek_x(y)) < 11.0:
        return False
    if 135 <= x <= 455 and any(abs(y - yr) < 7.5 for yr in (180, 240, 300)):
        return False
    if 65 <= y <= 335 and any(abs(x - xr) < 7.5 for xr in (160, 245, 330, 415)):
        return False
    if -395 <= x <= -105 and any(abs(y - yr) < 7.5 for yr in (-140, -210, -280)):
        return False
    if -315 <= y <= -95 and any(abs(x - xr) < 7.5 for xr in (-360, -260, -160)):
        return False
    if 815 <= x <= 1185 and any(abs(y - yr) < 7.5 for yr in (-120, -200, -280, 600, 690, 780)):
        return False
    for bx, by, br in building_boxes:
        if (x - bx) ** 2 + (y - by) ** 2 < br * br:
            return False
    return True


def _add_conifer(trunks, conifers, x, y, z0, h, rng, detail=True):
    """Layered scalloped spruce/pine embedded cleanly into terrain height z0."""
    lean_x = rng.uniform(-0.022, 0.022) * h
    lean_y = rng.uniform(-0.022, 0.022) * h
    r_trunk = h * 0.036
    zb = z0 - 0.6  # embed root collar into hillside slope
    n_t = 5
    for i in range(n_t):
        a0, a1 = i * math.tau / n_t, (i + 1) * math.tau / n_t
        c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
        p0 = (x + r_trunk * c0, y + r_trunk * s0, zb)
        p1 = (x + r_trunk * c1, y + r_trunk * s1, zb)
        p2 = (x + lean_x * 0.55 + r_trunk * 0.45 * c1, y + lean_y * 0.55 + r_trunk * 0.45 * s1, z0 + h * 0.62)
        p3 = (x + lean_x * 0.55 + r_trunk * 0.45 * c0, y + lean_y * 0.55 + r_trunk * 0.45 * s0, z0 + h * 0.62)
        trunks.add_quad(p0, p1, p2, p3, (i / n_t, 0.0), ((i + 1) / n_t, 0.0), ((i + 1) / n_t, 1.0), (i / n_t, 1.0),
                        (c0, s0, 0.0), (c1, s1, 0.0), (c1, s1, 0.0), (c0, s0, 0.0))

    tiers = ((0.18, 0.48, 0.29), (0.36, 0.66, 0.25), (0.54, 0.84, 0.19), (0.72, 1.00, 0.12)) if detail else (
        (0.18, 0.56, 0.29), (0.44, 0.80, 0.23), (0.68, 1.00, 0.14)
    )
    n_b = 8 if detail else 6
    phase0 = rng.uniform(0.0, math.tau)
    for idx, (z0f, z1f, rf) in enumerate(tiers):
        za, zc = z0 + h * z0f, z0 + h * z1f
        cx0, cy0 = x + lean_x * z0f, y + lean_y * z0f
        cx1, cy1 = x + lean_x * z1f, y + lean_y * z1f
        r_base = h * rf
        ph = phase0 + idx * 0.42
        tip = (cx1, cy1, zc)
        ring = []
        for i in range(n_b):
            ang = ph + i * math.tau / n_b
            scallop = 1.12 if (i % 2 == 0) else 0.78
            r = r_base * scallop
            ring.append((cx0 + r * math.cos(ang), cy0 + r * math.sin(ang), za, math.cos(ang), math.sin(ang)))
        for i in range(n_b):
            j = (i + 1) % n_b
            p0, p1 = ring[i][:3], ring[j][:3]
            n0 = (ring[i][3] * 0.85, ring[i][4] * 0.85, 0.52)
            n1 = (ring[j][3] * 0.85, ring[j][4] * 0.85, 0.52)
            ua, ub = i / n_b, (i + 1) / n_b
            conifers.add_tri(p0, p1, tip, (ua, 0.0), (ub, 0.0), ((ua + ub) * 0.5, 1.0), n0, n1, (0.0, 0.0, 1.0))


def _add_deciduous(trunks, deciduous, x, y, z0, h, rng, detail=True):
    """Organic multi-lobe deciduous tree embedded cleanly into terrain height z0."""
    r_trunk = h * 0.042
    n_t = 5
    zb = z0 - 0.6
    trunk_top = z0 + h * 0.44
    for i in range(n_t):
        a0, a1 = i * math.tau / n_t, (i + 1) * math.tau / n_t
        c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
        p0 = (x + r_trunk * c0, y + r_trunk * s0, zb)
        p1 = (x + r_trunk * c1, y + r_trunk * s1, zb)
        p2 = (x + r_trunk * 0.65 * c1, y + r_trunk * 0.65 * s1, trunk_top)
        p3 = (x + r_trunk * 0.65 * c0, y + r_trunk * 0.65 * s0, trunk_top)
        trunks.add_quad(p0, p1, p2, p3, (i / n_t, 0.0), ((i + 1) / n_t, 0.0), ((i + 1) / n_t, 1.0), (i / n_t, 1.0),
                        (c0, s0, 0.0), (c1, s1, 0.0), (c1, s1, 0.0), (c0, s0, 0.0))

    pick = rng.random()
    col, row = (1, 1) if pick < 0.13 else ((0, 0), (1, 0), (0, 1))[int(pick * 100) % 3]
    u0, u1 = col * 0.5 + 0.02, (col + 1) * 0.5 - 0.02
    v0, v1 = 1.0 - (row + 1) * 0.5 + 0.02, 1.0 - row * 0.5 - 0.02

    lobes = [(0.0, 0.0, z0 + h * 0.72, h * 0.30, h * 0.27),
             (rng.uniform(-0.14, 0.14) * h, rng.uniform(-0.14, 0.14) * h, z0 + h * 0.60, h * 0.25, h * 0.22)]
    if detail:
        lobes.append((rng.uniform(-0.14, 0.14) * h, rng.uniform(-0.14, 0.14) * h, z0 + h * 0.63, h * 0.24, h * 0.21))
    n_seg = 6 if detail else 5
    for ox, oy, cz, rx, rz in lobes:
        cx, cy = x + ox, y + oy
        top = (cx, cy, cz + rz)
        bot = (cx, cy, cz - rz * 0.78)
        ang0 = rng.uniform(0.0, math.tau)
        mid = []
        for i in range(n_seg):
            a = ang0 + i * math.tau / n_seg
            jr = rx * rng.uniform(0.86, 1.14)
            jz = cz + rng.uniform(-0.08, 0.10) * rz
            mid.append((cx + jr * math.cos(a), cy + jr * math.sin(a), jz, math.cos(a), math.sin(a)))
        for i in range(n_seg):
            j = (i + 1) % n_seg
            p0, p1 = mid[i][:3], mid[j][:3]
            n0 = (mid[i][3] * 0.9, mid[i][4] * 0.9, 0.42)
            n1 = (mid[j][3] * 0.9, mid[j][4] * 0.9, 0.42)
            ua = u0 + (u1 - u0) * (i / n_seg)
            ub = u0 + (u1 - u0) * ((i + 1) / n_seg)
            um = (ua + ub) * 0.5
            deciduous.add_tri(p0, p1, top, (ua, (v0 + v1) * 0.5), (ub, (v0 + v1) * 0.5), (um, v1),
                              n0, n1, (0.0, 0.0, 1.0))
            n0b = (mid[i][3] * 0.9, mid[i][4] * 0.9, -0.45)
            n1b = (mid[j][3] * 0.9, mid[j][4] * 0.9, -0.45)
            deciduous.add_tri(p1, p0, bot, (ub, (v0 + v1) * 0.5), (ua, (v0 + v1) * 0.5), (um, v0),
                              n1b, n0b, (0.0, 0.0, -1.0))


def _add_pitched_building(bldg, glass, x, y, w, d, h, roof_h, wall_tile, roof_tile, yaw=0.0,
                          door_tile=None, windows=True, chimney=False):
    """Textured pitched-roof building with concrete hillside foundation skirt so it never floats on slopes."""
    z0 = terrain_z(x, y)
    if z0 > 0.1:
        # Solid concrete plinth embedded 3.5 m into sloped hillsides.
        bldg.box_tile(x, y, z0 - 3.5, w + 0.4, d + 0.4, 3.6, (3, 1), yaw=yaw)
    bldg.box_tile(x, y, z0, w, d, h, wall_tile, yaw=yaw)
    c, s = math.cos(yaw), math.sin(yaw)

    def pt(lx, ly, lz):
        return (x + lx * c - ly * s, y + lx * s + ly * c, z0 + lz)

    col_w, row_w = wall_tile
    uw0, uw1 = (col_w + 0.02) * 0.25, (col_w + 0.98) * 0.25
    vw0, vw1 = 1.0 - (row_w + 0.98) * 0.25, 1.0 - (row_w + 0.02) * 0.25
    hx, hy = w * 0.5, d * 0.5
    bldg.add_tri(pt(hx, -hy, h), pt(hx, hy, h), pt(hx, 0.0, h + roof_h),
                 (uw0, vw0), (uw1, vw0), ((uw0 + uw1) * 0.5, vw1))
    bldg.add_tri(pt(-hx, hy, h), pt(-hx, -hy, h), pt(-hx, 0.0, h + roof_h),
                 (uw0, vw0), (uw1, vw0), ((uw0 + uw1) * 0.5, vw1))

    col_r, row_r = roof_tile
    ur0, ur1 = (col_r + 0.02) * 0.25, (col_r + 0.98) * 0.25
    vr0, vr1 = 1.0 - (row_r + 0.98) * 0.25, 1.0 - (row_r + 0.02) * 0.25
    ox, oy = hx + 0.45, hy + 0.55
    bldg.add_quad(pt(-ox, -oy, h - 0.18), pt(ox, -oy, h - 0.18), pt(ox, 0.0, h + roof_h + 0.08),
                  pt(-ox, 0.0, h + roof_h + 0.08), (ur0, vr0), (ur1, vr0), (ur1, vr1), (ur0, vr1))
    bldg.add_quad(pt(ox, oy, h - 0.18), pt(-ox, oy, h - 0.18), pt(-ox, 0.0, h + roof_h + 0.08),
                  pt(ox, 0.0, h + roof_h + 0.08), (ur0, vr0), (ur1, vr0), (ur1, vr1), (ur0, vr1))

    if door_tile is not None:
        bldg.box_tile(x + (hy + 0.06) * s, y - (hy + 0.06) * c, z0, w * 0.68, 0.14, h * 0.84, door_tile, yaw=yaw)

    if chimney:
        cx_l, cy_l = hx * 0.45, hy * 0.35
        bldg.box_tile(x + cx_l * c - cy_l * s, y + cx_l * s + cy_l * c, z0 + h + roof_h * 0.3,
                      0.75, 0.75, roof_h * 0.95 + 0.6, (1, 1), yaw=yaw)

    if windows:
        rows_z = [h * 0.42] if h < 4.8 else [h * 0.28, h * 0.68]
        n_win = max(2, min(5, int(w / 3.4)))
        for wz in rows_z:
            for k in range(n_win):
                lx = -hx * 0.72 + (w * 0.72) * (k + 0.5) / n_win
                if door_tile is not None and wz < h * 0.55 and abs(lx) < w * 0.36:
                    continue
                for side in (-1.0, 1.0):
                    ly = side * (hy + 0.05)
                    p0 = pt(lx - 0.62, ly, wz - 0.58)
                    p1 = pt(lx + 0.62, ly, wz - 0.58)
                    p2 = pt(lx + 0.62, ly, wz + 0.58)
                    p3 = pt(lx - 0.62, ly, wz + 0.58)
                    if side > 0:
                        glass.add_quad(p1, p0, p3, p2, (0, 0), (1, 0), (1, 1), (0, 1))
                    else:
                        glass.add_quad(p0, p1, p2, p3, (0, 0), (1, 0), (1, 1), (0, 1))


def _add_control_tower(bldg, glass, x, y):
    z0 = terrain_z(x, y)
    bldg.box_tile(x, y, z0, 6.2, 6.2, 3.2, (3, 1))
    bldg.cylinder_tile(x, y, z0 + 3.2, 8.2, 2.35, 1.95, (3, 1), n=8)
    bldg.cylinder_tile(x, y, z0 + 11.2, 0.45, 3.45, 3.45, (1, 3), n=8)
    n = 8
    r_bot, r_top, z_bot, z_top = 2.45, 2.95, z0 + 11.65, z0 + 14.15
    for i in range(n):
        a0, a1 = i * math.tau / n, (i + 1) * math.tau / n
        c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
        p0 = (x + r_bot * c0, y + r_bot * s0, z_bot)
        p1 = (x + r_bot * c1, y + r_bot * s1, z_bot)
        p2 = (x + r_top * c1, y + r_top * s1, z_top)
        p3 = (x + r_top * c0, y + r_top * s0, z_top)
        glass.add_quad(p0, p1, p2, p3, (0, 0), (1, 0), (1, 1), (0, 1))
    bldg.cylinder_tile(x, y, z0 + 14.15, 0.55, 3.55, 3.25, (2, 0), n=8)
    bldg.cylinder_tile(x, y, z0 + 14.70, 0.90, 1.1, 0.85, (0, 3), n=10)
    bldg.cylinder_tile(x + 1.4, y, z0 + 14.70, 3.6, 0.10, 0.05, (3, 2), n=6)


def _add_water_tower(bldg, x, y):
    z0 = terrain_z(x, y)
    for sx in (-2.4, 2.4):
        for sy in (-2.4, 2.4):
            bldg.box_tile(x + sx, y + sy, z0 - 2.0, 0.42, 0.42, 14.2, (1, 3))
    bldg.cylinder_tile(x, y, z0 + 11.8, 0.4, 3.6, 3.6, (1, 3), n=14)
    bldg.cylinder_tile(x, y, z0 + 12.2, 5.4, 3.4, 3.4, (3, 2), n=16)
    bldg.cylinder_tile(x, y, z0 + 17.6, 2.2, 3.5, 0.15, (2, 0), n=16)


def _add_wind_turbine(bldg, x, y, yaw=0.0, blade_phase=0.0):
    """Tall hilltop 3-blade wind turbine (48 m hub height, 23 m blades) — awesome aerial landmark!"""
    z0 = terrain_z(x, y)
    hub_h = 48.0
    bldg.cylinder_tile(x, y, z0 - 2.5, 3.2, 3.4, 2.8, (3, 1), n=10)       # concrete base
    bldg.cylinder_tile(x, y, z0 + 0.5, hub_h, 1.95, 0.92, (0, 3), n=10)    # tapered white tower
    c, s = math.cos(yaw), math.sin(yaw)
    bldg.box_tile(x, y, z0 + hub_h - 0.8, 6.2, 2.3, 2.3, (0, 3), yaw=yaw)  # nacelle
    # Nose spinner + 3 swept white turbine blades with red tips.
    hx, hy, hz = x + 3.4 * c, y + 3.4 * s, z0 + hub_h + 0.35
    bldg.cylinder_tile(hx, hy, hz - 0.85, 1.7, 0.95, 0.95, (0, 3), n=8)
    # Plane perpendicular to nacelle heading (c, s, 0): right vector (-s, c, 0), up vector (0, 0, 1).
    rx, ry = -s, c
    for k in range(3):
        a = blade_phase + k * (math.tau / 3.0)
        ca, sa = math.cos(a), math.sin(a)
        dx_b, dy_b, dz_b = rx * ca, ry * ca, sa
        # Blade chord vector perpendicular to span in rotor plane.
        px_b, py_b, pz_b = -rx * sa, -ry * sa, ca
        # Main white blade (0..19 m) + red safety tip (19..23 m).
        for r0, r1, w0, w1, tile in ((0.8, 19.0, 1.05, 0.42, (0, 3)), (19.0, 23.0, 0.42, 0.16, (3, 2))):
            col, row = tile
            u0, u1 = (col + 0.05) * 0.25, (col + 0.95) * 0.25
            v0, v1 = 1.0 - (row + 0.95) * 0.25, 1.0 - (row + 0.05) * 0.25
            p0 = (hx + dx_b * r0 - px_b * w0, hy + dy_b * r0 - py_b * w0, hz + dz_b * r0 - pz_b * w0)
            p1 = (hx + dx_b * r0 + px_b * w0, hy + dy_b * r0 + py_b * w0, hz + dz_b * r0 + pz_b * w0)
            p2 = (hx + dx_b * r1 + px_b * w1, hy + dy_b * r1 + py_b * w1, hz + dz_b * r1 + pz_b * w1)
            p3 = (hx + dx_b * r1 - px_b * w1, hy + dy_b * r1 - py_b * w1, hz + dz_b * r1 - pz_b * w1)
            # Double-sided blade quad so it renders cleanly from front and behind.
            bldg.add_quad(p0, p1, p2, p3, (u0, v0), (u1, v0), (u1, v1), (u0, v1))
            bldg.add_quad(p3, p2, p1, p0, (u0, v0), (u1, v0), (u1, v1), (u0, v1))


def _add_radio_tower(bldg, x, y, height=44.0):
    """Red/white hilltop broadcast / telecom lattice tower + equipment shelter."""
    z0 = terrain_z(x, y)
    bldg.box_tile(x, y, z0 - 2.0, 5.5, 5.5, 2.5, (3, 1))
    bldg.cylinder_tile(x, y, z0 + 0.4, height, 1.55, 0.22, (3, 2), n=6)
    # Microwave dish platforms.
    for dz, rad in ((height * 0.55, 2.1), (height * 0.80, 1.6)):
        bldg.cylinder_tile(x, y, z0 + dz, 0.35, rad, rad, (1, 3), n=8)
    bldg.box_tile(x, y, z0 + height, 0.65, 0.65, 0.85, (3, 3))  # beacon cap
    bldg.box_tile(x + 5.8, y, z0 - 1.5, 5.0, 4.0, 4.4, (3, 1))  # equipment hut


def _add_power_pylon(bldg, x, y, yaw=0.0):
    """High-voltage steel transmission tower with dual crossarms marching over the valley & hills."""
    z0 = terrain_z(x, y)
    bldg.cylinder_tile(x, y, z0 - 2.5, 26.0, 2.4, 0.55, (1, 3), n=4)
    bldg.box_tile(x, y, z0 + 16.5, 1.2, 13.5, 0.85, (1, 3), yaw=yaw)
    bldg.box_tile(x, y, z0 + 21.8, 1.0, 10.5, 0.75, (1, 3), yaw=yaw)
    bldg.cylinder_tile(x, y, z0 + 23.5, 3.2, 0.55, 0.08, (1, 3), n=4)


def _add_solar_farm(bldg, glass, x0, y0, rows=5, cols=6):
    """Grid of tilted blue photovoltaic solar arrays + inverter station."""
    for r in range(rows):
        for c in range(cols):
            px, py = x0 + c * 9.5, y0 + r * 7.5
            z0 = terrain_z(px, py)
            bldg.box_tile(px, py, z0 - 0.5, 0.4, 0.4, 1.6, (1, 3))
            # Tilted south-facing solar panel quad.
            p0 = (px - 3.6, py - 1.8, z0 + 0.9)
            p1 = (px + 3.6, py - 1.8, z0 + 0.9)
            p2 = (px + 3.6, py + 1.8, z0 + 2.6)
            p3 = (px - 3.6, py + 1.8, z0 + 2.6)
            glass.add_quad(p0, p1, p2, p3, (0, 0), (1, 0), (1, 1), (0, 1))
            bldg.add_quad(p3, p2, p1, p0, (0.26, 0.02), (0.48, 0.02), (0.48, 0.24), (0.26, 0.24))
    z_s = terrain_z(x0 - 10, y0 + 12)
    bldg.box_tile(x0 - 10, y0 + 12, z_s - 1.5, 7.0, 5.0, 4.6, (0, 0))


def _add_bridge(bldg, y_pos):
    """Steel girder highway bridge spanning the winding valley river at y_pos."""
    cx = _creek_x(y_pos)
    z0 = terrain_z(cx, y_pos)
    deck_z = max(z0, 0.0) + 2.6
    # Concrete abutments + deck + steel side trusses.
    bldg.box_tile(cx - 16.0, y_pos, z0 - 1.0, 5.0, 11.5, 4.0, (3, 1))
    bldg.box_tile(cx + 16.0, y_pos, z0 - 1.0, 5.0, 11.5, 4.0, (3, 1))
    bldg.box_tile(cx, y_pos, deck_z, 34.0, 10.6, 0.8, (3, 1))
    for side in (-5.1, 5.1):
        bldg.box_tile(cx, y_pos + side, deck_z + 0.8, 32.0, 0.45, 3.8, (1, 3))
        for bx in (-12, -4, 4, 12):
            bldg.box_tile(cx + bx, y_pos + side, deck_z + 0.8, 0.55, 0.65, 4.4, (1, 3))
    # Overhead steel cross-braces so pilots can even fly over/under!
    for bx in (-12, -4, 4, 12):
        bldg.box_tile(cx + bx, y_pos, deck_z + 4.8, 0.55, 10.6, 0.55, (1, 3))


def _add_industrial_yard(bldg, glass, x, y, yaw=0.0):
    """Warehouse, storage tanks, and stacked shipping containers."""
    _add_pitched_building(bldg, glass, x, y, 32, 16, 6.8, 2.4, (0, 0), (2, 0), yaw=yaw, door_tile=(1, 0))
    _add_pitched_building(bldg, glass, x + 28, y - 20, 22, 12, 5.4, 2.0, (3, 1), (2, 2), yaw=yaw, door_tile=(1, 0))
    for i, (ox, oy, tile) in enumerate((
        (-16, -18, (3, 3)), (-16, -21.5, (1, 2)), (-16, -18, (0, 3)),
        (-2, -19, (3, 0)), (-2, -22.5, (3, 3)),
    )):
        z_c = terrain_z(x + ox, y + oy) + (2.7 if i == 2 else 0.0)
        bldg.box_tile(x + ox, y + oy, z_c - (0.0 if i == 2 else 1.0), 11.5, 2.5, 2.7 + (0.0 if i == 2 else 1.0),
                      tile, yaw=yaw)
    for ty in (18, 28):
        z_t = terrain_z(x - 18, y + ty)
        bldg.cylinder_tile(x - 18, y + ty, z_t - 1.5, 8.5, 4.2, 4.2, (0, 3), n=14)


def _add_parked_plane(bldg, glass, x, y, yaw=0.0):
    c, s = math.cos(yaw), math.sin(yaw)

    def off(lx, ly):
        return x + lx * c - ly * s, y + lx * s + ly * c

    bldg.box_tile(*off(0.0, 0.0), 0.72, 6.4, 1.15, 1.18, (0, 3), yaw=yaw)
    bldg.box_tile(*off(0.4, 0.0), 1.88, 1.55, 10.6, 0.18, (0, 3), yaw=yaw)
    bldg.box_tile(*off(-2.8, 0.0), 1.45, 0.75, 3.1, 0.12, (0, 3), yaw=yaw)
    bldg.box_tile(*off(-2.8, 0.0), 1.50, 1.05, 0.14, 1.45, (3, 2), yaw=yaw)
    bldg.box_tile(*off(1.6, 0.0), 1.32, 1.2, 1.18, 0.56, (1, 3), yaw=yaw)
    glass.box_tile(*off(1.75, 0.0), 1.38, 1.05, 1.20, 0.46, (0, 0), yaw=yaw)
    for lx, ly in ((2.3, 0.0), (-0.1, 1.15), (-0.1, -1.15)):
        bldg.box_tile(*off(lx, ly), 0.22, 0.12, 0.12, 0.56, (1, 3), yaw=yaw)
        bldg.box_tile(*off(lx, ly), 0.0, 0.48, 0.18, 0.48, (1, 3), yaw=yaw)
    for sy in (-1.0, 1.0):
        bldg.box_tile(*off(0.4, sy * 1.45), 0.85, 0.10, 1.9, 0.10, (1, 3), yaw=yaw)


def _add_truck(bldg, glass, x, y, yaw=0.0, body_tile=(3, 3)):
    c, s = math.cos(yaw), math.sin(yaw)

    def off(lx, ly):
        return x + lx * c - ly * s, y + lx * s + ly * c

    bldg.box_tile(*off(0.0, 0.0), 0.45, 5.4, 2.1, 1.2, body_tile, yaw=yaw)
    bldg.box_tile(*off(1.4, 0.0), 1.55, 2.1, 2.0, 1.0, body_tile, yaw=yaw)
    glass.box_tile(*off(1.5, 0.0), 1.65, 1.9, 2.04, 0.72, (0, 0), yaw=yaw)
    bldg.box_tile(*off(-1.1, 0.0), 0.45, 3.2, 2.15, 1.55, (0, 3), yaw=yaw)
    for lx in (-1.7, 1.7):
        for ly in (-1.02, 1.02):
            bldg.box_tile(*off(lx, ly), 0.0, 0.78, 0.30, 0.78, (1, 3), yaw=yaw)


def landscape(folder):
    rng = random.Random(3027)
    _build_rolling_terrain(folder)
    _build_mountains(folder)

    bldg = MeshBuilder("buildings")
    glass = MeshBuilder("glass")
    trunks = MeshBuilder("trunks")
    conifers = MeshBuilder("conifers")
    deciduous = MeshBuilder("deciduous")
    building_boxes = []

    def mark_bldg(x, y, r):
        building_boxes.append((x, y, r))

    # --- 1. Airfield Complex ---
    _add_pitched_building(bldg, glass, 42, 34, 26, 16, 5.8, 2.8, (0, 0), (2, 0), door_tile=(1, 0))
    mark_bldg(42, 34, 19)
    _add_pitched_building(bldg, glass, 74, 38, 18, 12, 4.6, 2.2, (0, 0), (2, 0), door_tile=(1, 0))
    mark_bldg(74, 38, 15)
    _add_pitched_building(bldg, glass, 158, -44, 22, 13, 5.0, 2.5, (3, 0), (2, 2), door_tile=(1, 0))
    mark_bldg(158, -44, 16)
    _add_pitched_building(bldg, glass, 182, -45, 13, 10, 4.0, 1.9, (0, 0), (2, 0), door_tile=(1, 0))
    mark_bldg(182, -45, 11)
    _add_control_tower(bldg, glass, 15, 31)
    mark_bldg(15, 31, 9)
    _add_water_tower(bldg, 96, 46)
    mark_bldg(96, 46, 8)
    bldg.box_tile(86, 20, 0.0, 10.5, 6.5, 0.3, (3, 1))
    for fy in (18.4, 21.6):
        bldg.box_tile(86, fy, 0.3, 6.8, 1.9, 1.9, (0, 3))
        bldg.box_tile(86, fy, 2.2, 0.5, 0.5, 0.5, (3, 3))
    mark_bldg(86, 20, 8)

    _add_parked_plane(bldg, glass, 24, 19, yaw=-0.45)
    _add_parked_plane(bldg, glass, 58, 19, yaw=0.20)
    _add_parked_plane(bldg, glass, 140, -34, yaw=1.35)
    _add_truck(bldg, glass, 72, 19, yaw=0.05, body_tile=(3, 3))
    _add_truck(bldg, glass, 36, 47, yaw=1.55, body_tile=(1, 2))
    _add_truck(bldg, glass, 150, -30, yaw=-0.6, body_tile=(0, 3))

    bldg.cylinder_tile(14, 10, 0.0, 4.9, 0.12, 0.09, (3, 2), n=8)
    for i in range(4):
        bldg.box_tile(14.35 + i * 0.36, 10.0, 4.55 - i * 0.06, 0.38, 0.36 - i * 0.06, 0.34 - i * 0.06,
                      (3, 3) if i % 2 == 0 else (0, 3))
    for x in range(-12, 225, 14):
        for y in (-6.8, 6.8):
            bldg.cylinder_tile(x, y, 0.0, 0.36, 0.09, 0.08, (3, 3), n=6)
        if not (132 <= x <= 194):
            bldg.box_tile(x, -16, 0.0, 0.16, 0.16, 0.85, (0, 2))
        if not (6 <= x <= 98):
            bldg.box_tile(x, 19, 0.0, 0.16, 0.16, 0.85, (0, 2))

    # --- 2. Four Rural Towns / Villages (~110 varied houses, shops, garages, water towers) ---
    house_walls = [(0, 1), (1, 1), (0, 2), (1, 2), (2, 3)]
    house_roofs = [(2, 1), (2, 2), (2, 0)]
    village_lots = []
    # (a) North Village
    for row_y in (162, 198, 222, 258, 282, 318):
        for x0 in range(178, 430, 34):
            if any(abs(x0 - xr) < 11 for xr in (160, 245, 330, 415)):
                continue
            village_lots.append((x0 + rng.uniform(-4, 4), row_y + rng.uniform(-3, 3), rng.choice([0.0, math.pi])))
    # (b) South-West Hamlet
    for row_y in (-122, -158, -192, -228, -262, -298):
        for x0 in range(-340, -120, 42):
            if any(abs(x0 - xr) < 12 for xr in (-360, -260, -160)):
                continue
            village_lots.append((x0 + rng.uniform(-5, 5), row_y + rng.uniform(-4, 4), rng.choice([0.0, math.pi * 0.5])))
    # (c) East Valley Town (around x=840..1160, y=-300..-100)
    for row_y in (-104, -142, -180, -222, -260, -298):
        for x0 in range(840, 1160, 44):
            if any(abs(x0 - xr) < 14 for xr in (860, 980, 1100)):
                continue
            village_lots.append((x0 + rng.uniform(-5, 5), row_y + rng.uniform(-4, 4), rng.choice([0.0, math.pi])))
    _add_water_tower(bldg, 1020, -160)
    mark_bldg(1020, -160, 10)
    # (d) North-East Foothill Town (around x=840..1160, y=580..800)
    for row_y in (582, 622, 668, 712, 758, 798):
        for x0 in range(840, 1160, 48):
            if any(abs(x0 - xr) < 14 for xr in (860, 990, 1120)):
                continue
            village_lots.append((x0 + rng.uniform(-5, 5), row_y + rng.uniform(-4, 4), rng.choice([0.0, math.pi * 0.5])))

    for idx, (hx, hy, hyaw) in enumerate(village_lots):
        if abs(hx - _creek_x(hy)) < 20:
            continue
        w = rng.uniform(9.0, 15.0)
        d = rng.uniform(7.2, 10.8)
        h = rng.choice([3.6, 4.2, 5.8, 6.6])
        roof_h = rng.uniform(2.0, 3.2)
        wt = house_walls[(idx * 3 + int(abs(hx))) % len(house_walls)]
        rt = house_roofs[(idx + int(abs(hy))) % len(house_roofs)]
        _add_pitched_building(bldg, glass, hx, hy, w, d, h, roof_h, wt, rt, yaw=hyaw, chimney=(idx % 2 == 0))
        mark_bldg(hx, hy, max(w, d) * 0.78)
        if idx % 3 == 0:
            gx, gy = hx + w * 0.72, hy + 2.5
            _add_pitched_building(bldg, glass, gx, gy, 5.5, 4.8, 2.8, 1.3, wt, rt, yaw=hyaw, windows=False)
            mark_bldg(gx, gy, 5.5)

    # --- 3. 26 Valley & Hillside Farmsteads (barns, silos, farmhouses across +-2400 m) ---
    farms = (
        (535, 145), (820, 275), (-620, 180), (225, -610), (-370, -483),
        (680, -340), (-720, -280), (-140, 520), (540, 520), (-580, 510),
        (890, -110), (-880, 45), (120, -380), (410, -290), (-210, 260), (760, 540),
        (1680, 620), (1750, -980), (-1650, 940), (-1680, -1120), (350, 1650),
        (-320, -1520), (2180, -260), (-2180, 240), (1120, 1680), (-1150, -1680),
    )
    for fi, (fx, fy) in enumerate(farms):
        yaw = rng.uniform(-0.35, 0.35)
        _add_pitched_building(bldg, glass, fx, fy, 19, 11, 4.8, 3.2, (3, 0), (2, 2), yaw=yaw, door_tile=(1, 0))
        mark_bldg(fx, fy, 16)
        for s_off in (12.5, 18.2):
            zs = terrain_z(fx + s_off, fy + 2.5)
            bldg.cylinder_tile(fx + s_off, fy + 2.5, zs - 2.0, 11.2, 2.4, 2.4, (0, 3), n=12)
            bldg.cylinder_tile(fx + s_off, fy + 2.5, zs + 9.2, 2.0, 2.55, 0.18, (2, 0), n=12)
            mark_bldg(fx + s_off, fy + 2.5, 4.8)
        _add_pitched_building(bldg, glass, fx + 34, fy - 18, 12.5, 9.0, 4.2, 2.3,
                              house_walls[fi % len(house_walls)], house_roofs[fi % len(house_roofs)],
                              yaw=yaw, chimney=True)
        mark_bldg(fx + 34, fy - 18, 11)

    # --- 4. Random Valley & Hilltop Infrastructure (wind farm, radio towers, pylons, solar, industrial, bridges) ---
    # 12 Hilltop Wind Turbines along the North Wind Ridge, East Butte, and South Highland!
    turbines = (
        (140, 940), (260, 960), (380, 980), (500, 955), (620, 920),
        (1240, 280), (1350, 200), (1460, 130),
        (180, -1100), (330, -1130), (480, -1105), (-1420, 560),
    )
    for ti, (tx, ty) in enumerate(turbines):
        _add_wind_turbine(bldg, tx, ty, yaw=-0.45 + 0.12 * (ti % 3), blade_phase=ti * 0.72)
        mark_bldg(tx, ty, 24)

    # 7 Hilltop Broadcast / Telecom / Fire-Lookout Towers on prominent hilltops!
    towers = (
        (-620, 1280, 54.0), (1450, -520, 52.0), (-1380, -680, 48.0),
        (-1480, 620, 46.0), (2150, 1250, 56.0), (2100, -1480, 54.0), (380, 1080, 44.0),
    )
    for tx, ty, th in towers:
        _add_radio_tower(bldg, tx, ty, height=th)
        mark_bldg(tx, ty, 16)

    # 16 High-Voltage Steel Transmission Pylons marching across the valley & hills!
    for i in range(16):
        px = -2250.0 + i * 310.0
        py = -760.0 + 140.0 * math.sin(i * 0.45)
        if abs(px - _creek_x(py)) < 25:
            px += 40.0
        _add_power_pylon(bldg, px, py, yaw=0.0)
        mark_bldg(px, py, 14)

    # 2 Photovoltaic Solar Farms + 3 Industrial Logistics Yards + 4 River Bridges!
    _add_solar_farm(bldg, glass, 580, -120, rows=5, cols=6)
    mark_bldg(605, -105, 42)
    _add_solar_farm(bldg, glass, -840, 320, rows=4, cols=6)
    mark_bldg(-815, 335, 38)

    for ix, iy, iyaw in ((660, 290, 0.12), (-980, -420, -0.20), (1560, 80, 0.35)):
        _add_industrial_yard(bldg, glass, ix, iy, yaw=iyaw)
        mark_bldg(ix, iy, 48)

    for by in (-1520, -760, 62, 760, 1520):
        _add_bridge(bldg, by)
        mark_bldg(_creek_x(by), by, 26)

    # --- 5. Dense Forests Across the Entire 6.4 x 6.4 km Valley & Hills (~5,200+ textured trees!) ---
    tree_spots = []

    def try_tree(x, y, conifer_prob=0.65, h_min=7.0, h_max=16.5):
        if abs(x) > 2950 or abs(y) > 2950:
            return
        if not _clear_for_tree(x, y, building_boxes):
            return
        h = rng.uniform(h_min, h_max)
        near = (abs(x - 100.0) < 620.0 and abs(y) < 420.0)
        tree_spots.append((x, y, h, rng.random() < conifer_prob, near))

    # (a) Lush scenic airfield perimeter treeline.
    for y_band, x0, x1, step in (
        (-40, -140, 320, 8), (-58, -180, 360, 7), (-82, -220, 420, 8),
        (56, -150, 330, 9), (78, -200, 420, 8), (102, -220, 440, 9),
    ):
        for gx in range(x0, x1, step):
            try_tree(gx + rng.uniform(-3.0, 3.0), y_band + rng.uniform(-7.0, 7.0),
                     conifer_prob=0.68, h_min=7.5, h_max=15.5)

    for gx in range(-260, -48, 13):
        for gy in range(-75, 76, 13):
            if -24 <= gy <= 24 and gx > -95:
                continue
            try_tree(gx + rng.uniform(-4.5, 4.5), gy + rng.uniform(-4.5, 4.5),
                     conifer_prob=0.65, h_min=8.0, h_max=16.0)
    for gx in range(268, 455, 14):
        for gy in range(-85, 86, 14):
            if -22 <= gy <= 22 and gx < 330:
                continue
            try_tree(gx + rng.uniform(-5.0, 5.0), gy + rng.uniform(-5.0, 5.0),
                     conifer_prob=0.62, h_min=7.5, h_max=15.0)

    # (b) 41 dense forest woodlots & hillside conifer stands across +-2800 m (~3,400 trees!).
    for cx, cy, rx, ry in _woodlot_zones():
        area_scale = 185 if (abs(cx) < 700 and abs(cy) < 700) else 680
        count = max(35, min(145, int(rx * ry / area_scale)))
        z_center = terrain_z(cx, cy)
        c_prob = 0.84 if z_center > 35.0 else (0.72 if (cx + cy) % 2 == 0 else 0.48)
        for _ in range(count):
            ang = rng.uniform(0.0, math.tau)
            rad = math.sqrt(rng.random())
            tx = cx + math.cos(ang) * rx * rad
            ty = cy + math.sin(ang) * ry * rad
            try_tree(tx, ty, conifer_prob=c_prob, h_min=8.0, h_max=18.5)

    # (c) Natural scattered hillside & valley-wide trees so no region feels barren (~950 trees!).
    for _ in range(950):
        tx = rng.uniform(-2700.0, 2700.0)
        ty = rng.uniform(-2700.0, 2700.0)
        tz = terrain_z(tx, ty)
        try_tree(tx, ty, conifer_prob=0.80 if tz > 30.0 else 0.50, h_min=8.5, h_max=19.0)

    # (d) Winding tree-lined river corridor across the full +-2600 m valley.
    for ym in range(-2600, 2600, 18):
        cx = _creek_x(ym)
        for side in (-1.0, 1.0):
            if rng.random() < 0.78:
                try_tree(cx + side * rng.uniform(13.0, 26.0), ym + rng.uniform(-5.0, 5.0),
                         conifer_prob=0.35, h_min=7.5, h_max=15.0)

    # (e) Farm windbreaks & village yard trees.
    for fx, fy in farms:
        for i in range(10):
            try_tree(fx - 45 + 9.5 * i, fy + 26 + rng.uniform(-4, 4), conifer_prob=0.72, h_min=7.0, h_max=14.0)
    for hx, hy, _ in village_lots:
        if rng.random() < 0.75:
            try_tree(hx + rng.uniform(-14, 14), hy + rng.uniform(-12, 12), conifer_prob=0.32, h_min=6.5, h_max=12.0)

    for tx, ty, th, is_conifer, near in tree_spots:
        tz = terrain_z(tx, ty)
        if is_conifer:
            _add_conifer(trunks, conifers, tx, ty, tz, th, rng, detail=near)
        else:
            _add_deciduous(trunks, deciduous, tx, ty, tz, th, rng, detail=near)

    bldg.write(folder)
    glass.write(folder)
    trunks.write(folder)
    conifers.write(folder)
    deciduous.write(folder)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    textures(folder)
    surface_meshes(folder)
    landscape(folder)
