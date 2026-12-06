"""Build rich PBR visual scenery for the interactive airfield, forests, village, and mountains."""
import math
from pathlib import Path
import random
import sys
import xml.etree.ElementTree as ET


VISUAL_LAYERS = (
    # (mesh_name, albedo_tex, normal_tex, roughness_tex, roughness, metalness, cast_shadows, emissive)
    ("ground", "airfield.jpg", "airfield_n.jpg", "airfield_r.jpg", 0.90, 0.0, False, False),
    ("pastures", "farmland.jpg", "farmland_n.jpg", "farmland_r.jpg", 0.90, 0.0, False, False),
    ("pad", "helipad.jpg", "helipad_n.jpg", None, 0.85, 0.0, False, False),
    ("hills", "mountains.jpg", "mountains_n.jpg", None, 0.96, 0.0, False, False),
    ("buildings", "arch_atlas.jpg", "arch_atlas_n.jpg", "arch_atlas_r.jpg", 0.78, 0.12, True, False),
    ("glass", "glass.jpg", None, None, 0.08, 0.25, False, False),
    ("trunks", "bark.jpg", "bark_n.jpg", None, 0.94, 0.0, True, False),
    ("conifers", "pine.jpg", "pine_n.jpg", None, 0.88, 0.0, True, False),
    ("deciduous", "leaves.jpg", "leaves_n.jpg", None, 0.85, 0.0, True, False),
    ("sky", "clouds.jpg", None, None, 1.0, 0.0, False, True),
)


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


def _creek_x(y_m):
    """Winding valley creek centerline X (metres) as a function of Y (metres)."""
    return -360.0 + 165.0 * math.sin(y_m / 240.0 + 0.4) + 0.28 * y_m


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

    # Dark mossy forest-floor strips under the airfield perimeter woods.
    for x0, y0, x1, y1 in (
        (-295, 76, 465, 250), (-295, -250, 465, -62), (-295, -62, -62, 76), (275, -62, 465, 76)
    ):
        rect(x0, y0, x1, y1, (68, 86, 48))

    # Mowed airfield grass infield.
    rect(-36, -28, 250, 34, (90, 122, 62), 232)
    for x in range(-34, 248, 7):
        rect(x, -27, x + 3.5, 33, (98, 131, 68))

    # County road + airport access road with dark asphalt shoulders & dashed centerline.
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

    # Concrete apron, hangar pads, and taxiways.
    line([(52, 58), (52, 30), (30, 16), (30, 6)], (92, 95, 92), 6.0, 195)
    line([(145, 6), (145, -24), (156, -34)], (92, 95, 92), 5.0, 195)
    rect(8, 12, 96, 48, (148, 146, 136), 205)
    rect(134, -56, 192, -24, (144, 142, 134), 205)
    # Concrete slab joints on apron.
    for x in range(10, 96, 6):
        line([(x, 12), (x, 48)], (126, 124, 116), 0.10)
    for y in range(14, 48, 6):
        line([(8, y), (96, y)], (126, 124, 116), 0.10)
    # Yellow taxiway lead-in lines.
    line([(30, 4), (30, 16), (48, 22), (82, 22)], (224, 194, 86), 0.22)
    line([(145, -4), (145, -36), (160, -36)], (224, 194, 86), 0.22)

    # Paved asphalt runway (239 m x 12 m) with weathered shoulder, numbers, and skid marks.
    rect(-16, -7.2, 227, 7.2, (95, 98, 86), 220)
    rect(-14, -6.0, 225, 6.0, (56, 60, 62), 178)
    # Touchdown tire rubber streaks.
    for x0 in (12, 192):
        for dy in (-1.6, -0.9, 0.9, 1.6):
            line([(x0, dy), (x0 + 18, dy)], (42, 44, 46), 0.45, 165)
    # Edge lines and threshold piano keys.
    for side in (-1, 1):
        line([(-13, side * 5.65), (224, side * 5.65)], (220, 216, 194), 0.18)
        for y in (1.25, 2.15, 3.05, 3.95, 4.85):
            for start in (-12, 216):
                rect(start, side * y - 0.17, start + 6, side * y + 0.17, (232, 228, 210))
    for x in range(10, 204, 10):
        rect(x, -0.14, x + 4.5, 0.14, (226, 223, 206))
    # Aiming point bars.
    for start in (24, 178):
        for side in (-1, 1):
            rect(start, side * 2.5 - 0.65, start + 9, side * 2.5 + 0.65, (230, 226, 208))
    # East overrun circle mark.
    draw.ellipse([px(204.2, 2.8), px(209.8, -2.8)], outline=(232, 204, 108), width=3)
    line([(205.6, -1.4), (208.4, 1.4)], (238, 232, 208), 0.34)
    line([(205.6, 1.4), (208.4, -1.4)], (238, 232, 208), 0.34)

    # Winding creek clip on west side of airfield.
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

    # 2. Outer valley farmland (4096 x 4096 over [-2400, 2400]^2).
    fsize = (4096, 4096)
    far = Image.new("RGB", fsize, (86, 108, 60))
    frough = Image.new("L", fsize, 238)
    brush = ImageDraw.Draw(far)
    frbrush = ImageDraw.Draw(frough)
    parcels = random.Random(84)

    def fpx(x, y):
        return round((x + 2400.0) * (fsize[0] / 4800.0)), round((2400.0 - y) * (fsize[1] / 4800.0))

    for y in range(-64, fsize[1], 112):
        offset = parcels.randrange(120)
        for x in range(-160 + offset, fsize[0], 164):
            color = parcels.choice(pasture)
            brush.rectangle((x + 2, y + 2, x + 158, y + 106), fill=color)
            stripe = tuple(max(0, c - 7) for c in color)
            for k in range(8, 106, 8):
                brush.line((x + 2, y + k, x + 158, y + k), fill=stripe, width=1)

    # Forest floor patches across valley woodlots.
    rng_f = random.Random(901)
    for cx, cy, rx, ry in _woodlot_zones():
        p0, p1 = fpx(cx - rx, cy + ry), fpx(cx + rx, cy - ry)
        brush.ellipse([p0, p1], fill=(64, 84, 46))

    # Paved village streets (North Village + South Hamlet) & valley highways.
    for y_road in (180, 240, 300):
        pts = [fpx(140, y_road), fpx(450, y_road)]
        brush.line(pts, fill=(84, 86, 84), width=5)
        frbrush.line(pts, fill=190, width=5)
    for x_road in (160, 245, 330, 415):
        pts = [fpx(x_road, 65), fpx(x_road, 330)]
        brush.line(pts, fill=(84, 86, 84), width=5)
        frbrush.line(pts, fill=190, width=5)
    for y_road in (-140, -210, -280):
        pts = [fpx(-390, y_road), fpx(-110, y_road)]
        brush.line(pts, fill=(88, 90, 86), width=5)
        frbrush.line(pts, fill=190, width=5)
    for x_road in (-360, -260, -160):
        pts = [fpx(x_road, -100), fpx(x_road, -310)]
        brush.line(pts, fill=(88, 90, 86), width=5)
        frbrush.line(pts, fill=190, width=5)

    for n in range(-3, 4):
        if n == 0:
            continue
        pts = [fpx(xm, n * 620 + 95 * math.sin(xm / 420 + n)) for xm in range(-2400, 2420, 40)]
        brush.line(pts, fill=(116, 112, 92), width=6)
        brush.line(pts, fill=(84, 86, 84), width=4)
        frbrush.line(pts, fill=192, width=4)

    # Shimmering winding valley creek (roughness=38 -> specular water glints!).
    creek_far = [fpx(_creek_x(ym), ym) for ym in range(-2400, 2420, 20)]
    brush.line(creek_far, fill=(68, 92, 54), width=26)
    brush.line(creek_far, fill=(142, 132, 106), width=16)
    brush.line(creek_far, fill=(56, 94, 116), width=11)
    frbrush.line(creek_far, fill=36, width=11)

    n_far = _fbm(rng, fsize, [((64, 64), 0.55), ((256, 256), 0.30), ((640, 640), 0.15)])
    far_arr = np.asarray(far, dtype="float32") + (n_far - 0.5)[:, :, None] * 22.0
    Image.fromarray(np.clip(far_arr, 0, 255).astype("uint8")).save(folder / "farmland.jpg", quality=90)
    Image.fromarray(_height_to_normal(n_far, strength=2.2)).save(folder / "farmland_n.jpg", quality=86)
    frough.save(folder / "farmland_r.jpg", quality=86)

    # 3. High-detail concrete helipad (1024 x 1024).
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

    # 4. Mountain range texture (2048 x 512: bottom=forested foothills -> rock -> snow peaks).
    msize = (2048, 512)
    u_v = np.linspace(0.0, 1.0, msize[1], dtype="float32")[:, None]  # 0=top(peak), 1=bottom(base)
    elev = 1.0 - u_v
    n_m = _fbm(rng, msize, [((24, 8), 0.45), ((96, 24), 0.32), ((320, 80), 0.23)])
    n_ridge = _fbm(rng, msize, [((64, 16), 0.6), ((256, 64), 0.4)])
    e_var = np.clip(elev + (n_m - 0.5) * 0.24, 0.0, 1.0)
    # Blend forest green -> alpine tundra -> slate rock -> sunlit snow caps.
    forest = np.array([62, 88, 54], dtype="float32")
    rock = np.array([108, 114, 118], dtype="float32")
    snow = np.array([232, 236, 242], dtype="float32")
    t_rock = np.clip((e_var - 0.32) / 0.24, 0.0, 1.0)[:, :, None]
    t_snow = np.clip((e_var - 0.68) / 0.16, 0.0, 1.0)[:, :, None]
    col = forest * (1 - t_rock) + rock * t_rock
    col = col * (1 - t_snow) + snow * t_snow
    # Subtle sunlight & rock stratification.
    col += (n_ridge[:, :, None] - 0.5) * 34.0
    # Atmospheric aerial perspective haze (stronger toward horizon/high peaks).
    haze = np.array([162, 184, 206], dtype="float32")
    haze_amt = (0.22 + 0.16 * elev)[:, :, None]
    col = col * (1.0 - haze_amt) + haze * haze_amt
    Image.fromarray(np.clip(col, 0, 255).astype("uint8")).save(folder / "mountains.jpg", quality=92)
    Image.fromarray(_height_to_normal(n_m * 0.6 + n_ridge * 0.4, strength=3.8)).save(folder / "mountains_n.jpg", quality=88)

    # 5. PBR Foliage & Bark textures (512 x 512 each).
    _make_foliage_textures(folder, rng)

    # 6. 4x4 PBR Architectural Atlas (2048 x 2048: albedo + normal + roughness) + Glass.
    _make_arch_atlas(folder, rng)

    # 7. High-res Sky Dome (3072 x 768) with multi-octave sunlit cumulus clouds + sun glow.
    ssize = (3072, 768)
    el_row = np.linspace(1.0, 0.0, ssize[1], dtype="float32")[:, None]
    az_col = np.linspace(0.0, math.tau, ssize[0], dtype="float32")[None, :]
    # Sky zenith-to-horizon scattering gradient.
    zenith = np.array([58, 116, 188], dtype="float32")
    mid = np.array([124, 170, 218], dtype="float32")
    horiz = np.array([216, 224, 230], dtype="float32")
    sky = zenith * el_row[:, :, None] + mid * (1.0 - el_row[:, :, None])
    h_mix = np.clip((1.0 - el_row) ** 3.2, 0.0, 1.0)[:, :, None]
    sky = sky * (1.0 - h_mix) + horiz * h_mix

    # Sun direction aligns with SDF sun (-0.5, 0.35, -1) -> light comes from (+0.5, -0.35, +1).
    sun_az = math.atan2(-0.35, 0.5) % math.tau
    sun_el = math.atan2(1.0, math.hypot(0.5, 0.35)) / (math.pi * 0.5)
    d_az = np.minimum(np.abs(az_col - sun_az), math.tau - np.abs(az_col - sun_az))
    sun_dist = np.sqrt((d_az * 0.65) ** 2 + (el_row - sun_el) ** 2)
    sun_glow = np.exp(-sun_dist * 7.5)[:, :, None] * np.array([75, 58, 32], dtype="float32")
    sun_disc = np.exp(-((sun_dist / 0.045) ** 2))[:, :, None] * np.array([120, 112, 92], dtype="float32")
    sky = np.clip(sky + sun_glow + sun_disc, 0, 255)

    # Seamless multi-octave volumetric-style cumulus clouds.
    c1 = _fbm(rng, ssize, [((16, 6), 0.52), ((48, 16), 0.28), ((144, 48), 0.14), ((360, 120), 0.06)])
    for i in range(64):
        b = i / 64.0
        c1[:, i] = b * c1[:, i] + (1.0 - b) * c1[:, -1 - i]
    # Shift slightly up to fake sunlit top vs shaded bottom of cumulus puffs.
    c_top = np.roll(c1, -8, axis=0)
    shade = np.clip((c1 - c_top) * 5.0 + 0.62, 0.25, 1.0)[:, :, None]
    opacity = np.clip((c1 - 0.48) * 4.5, 0.0, 0.94) * np.minimum(1.0, el_row * 8.5) * np.minimum(1.0, (1.05 - el_row) * 3.0)
    cloud_lit = np.array([250, 248, 242], dtype="float32")
    cloud_shd = np.array([172, 184, 202], dtype="float32")
    cloud_col = cloud_shd * (1.0 - shade) + cloud_lit * shade
    sky = sky * (1.0 - opacity[:, :, None]) + cloud_col * opacity[:, :, None]
    Image.fromarray(np.clip(sky, 0, 255).astype("uint8")).save(folder / "clouds.jpg", quality=92)


def _make_foliage_textures(folder, rng):
    import numpy as np
    from PIL import Image

    sz = (512, 512)
    # Furrowed tree bark (vertical striations + rough normal).
    b_vert = _fbm(rng, sz, [((64, 8), 0.55), ((128, 16), 0.30), ((256, 32), 0.15)])
    b_fine = _fbm(rng, sz, [((128, 64), 0.5), ((256, 128), 0.5)])
    bark_h = b_vert * 0.72 + b_fine * 0.28
    bark_col = np.array([84, 66, 46], dtype="float32") + (bark_h[:, :, None] - 0.5) * np.array([58, 48, 36])
    Image.fromarray(np.clip(bark_col, 24, 155).astype("uint8")).save(folder / "bark.jpg", quality=90)
    Image.fromarray(_height_to_normal(bark_h, strength=4.5)).save(folder / "bark_n.jpg", quality=88)

    # Evergreen pine-needle foliage (mottled dark inner shadow + sunlit spruce tips).
    p_clump = _fbm(rng, sz, [((24, 24), 0.35), ((64, 64), 0.35), ((160, 160), 0.30)])
    p_needles = _fbm(rng, sz, [((128, 64), 0.5), ((256, 128), 0.5)])
    pine_h = p_clump * 0.6 + p_needles * 0.4
    dark_pine = np.array([26, 46, 26], dtype="float32")
    mid_pine = np.array([48, 82, 42], dtype="float32")
    lit_pine = np.array([82, 118, 58], dtype="float32")
    t1 = np.clip((pine_h - 0.25) / 0.35, 0.0, 1.0)[:, :, None]
    t2 = np.clip((pine_h - 0.58) / 0.28, 0.0, 1.0)[:, :, None]
    pine_col = dark_pine * (1 - t1) + mid_pine * t1
    pine_col = pine_col * (1 - t2) + lit_pine * t2
    Image.fromarray(np.clip(pine_col, 16, 185).astype("uint8")).save(folder / "pine.jpg", quality=91)
    Image.fromarray(_height_to_normal(pine_h, strength=4.2)).save(folder / "pine_n.jpg", quality=88)

    # 2x2 Deciduous foliage atlas (512 x 512 -> 4 varied species/seasonal hues in 1 draw call!).
    # (0,0) deep oak green, (1,0) bright birch/maple green, (0,1) olive meadow green, (1,1) warm golden autumn.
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
    draw = ImageDraw.Draw(atlas)
    rdraw = ImageDraw.Draw(rough)

    def tile_box(col, row):
        return col * T, row * T

    def put_h(col, row, arr):
        x0, y0 = tile_box(col, row)
        height[y0:y0 + T, x0:x0 + T] = arr

    n_tile = _fbm(rng, (T, T), [((16, 16), 0.45), ((64, 64), 0.35), ((192, 192), 0.20)])
    yy, xx = np.mgrid[0:T, 0:T].astype("float32")

    # (0,0) Corrugated metal hangar wall (vertical ribs).
    x0, y0 = tile_box(0, 0)
    rib = 0.5 + 0.5 * np.sin(xx * (math.tau / 16.0))
    col_arr = np.array([176, 180, 174], dtype="float32") + (rib[:, :, None] - 0.5) * 24 + (n_tile[:, :, None] - 0.5) * 14
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=150)
    put_h(0, 0, 0.35 + 0.5 * rib + 0.15 * n_tile)

    # (1,0) Hangar horizontal ribbed door (dark steel).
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

    # (3,0) Red barn vertical board-and-batten wood.
    x0, y0 = tile_box(3, 0)
    plank = ((xx % 24) < 3).astype("float32")
    col_arr = np.array([148, 56, 44], dtype="float32") - plank[:, :, None] * 28 + (n_tile[:, :, None] - 0.5) * 20
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=222)
    put_h(3, 0, 0.65 - 0.45 * plank + 0.15 * n_tile)

    # (0,1) Cream/ivory horizontal clapboard house siding.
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

    # (2,1) Warm terracotta/brown roof shingles.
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

    # (3,1) Architectural concrete (tower / foundations).
    x0, y0 = tile_box(3, 1)
    seam_c = ((yy % 64) < 3) | ((xx % 64) < 3)
    col_arr = np.array([170, 172, 168], dtype="float32") - seam_c[:, :, None] * 18 + (n_tile[:, :, None] - 0.5) * 18
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=215)
    put_h(3, 1, np.where(seam_c, 0.30, 0.55) + (n_tile - 0.5) * 0.25)

    # (0,2) Timber cottage horizontal log/wood siding.
    x0, y0 = tile_box(0, 2)
    log_h = 0.5 + 0.5 * np.sin(yy * (math.tau / 22.0))
    col_arr = np.array([154, 118, 82], dtype="float32") + (log_h[:, :, None] - 0.5) * 28 + (n_tile[:, :, None] - 0.5) * 16
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=218)
    put_h(0, 2, 0.25 + 0.6 * log_h + 0.1 * n_tile)

    # (1,2) Soft sage/blue-grey house siding.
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

    # (3,2) Aviation red/white checkerboard (water tower / windsock / mast).
    x0, y0 = tile_box(3, 2)
    chk = (((xx // 64).astype("int32") + (yy // 64).astype("int32")) % 2) == 0
    col_arr = np.where(chk[:, :, None], np.array([216, 68, 46], dtype="float32"), np.array([238, 236, 228], dtype="float32"))
    col_arr += (n_tile[:, :, None] - 0.5) * 10
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=145)
    put_h(3, 2, 0.5 + (n_tile - 0.5) * 0.15)

    # (0,3) Painted white steel / silos / parked GA aircraft.
    x0, y0 = tile_box(0, 3)
    band = ((yy % 64) < 3).astype("float32")
    col_arr = np.array([222, 226, 228], dtype="float32") - band[:, :, None] * 18 + (n_tile[:, :, None] - 0.5) * 10
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=120)
    put_h(0, 3, 0.55 - 0.25 * band + (n_tile - 0.5) * 0.1)

    # (1,3) Dark steel / vehicle chassis / tires.
    x0, y0 = tile_box(1, 3)
    col_arr = np.array([52, 56, 62], dtype="float32") + (n_tile[:, :, None] - 0.5) * 14
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=165)
    put_h(1, 3, 0.5 + (n_tile - 0.5) * 0.15)

    # (2,3) Warm ochre stucco house wall.
    x0, y0 = tile_box(2, 3)
    col_arr = np.array([204, 178, 134], dtype="float32") + (n_tile[:, :, None] - 0.5) * 20
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=226)
    put_h(2, 3, 0.5 + (n_tile - 0.5) * 0.35)

    # (3,3) Aviation safety orange / yellow accents (fuel truck, windsock, PAPI).
    x0, y0 = tile_box(3, 3)
    col_arr = np.array([228, 128, 36], dtype="float32") + (n_tile[:, :, None] - 0.5) * 14
    atlas.paste(Image.fromarray(np.clip(col_arr, 0, 255).astype("uint8")), (x0, y0))
    rdraw.rectangle((x0, y0, x0 + T, y0 + T), fill=130)
    put_h(3, 3, 0.5 + (n_tile - 0.5) * 0.12)

    atlas.save(folder / "arch_atlas.jpg", quality=92)
    Image.fromarray(_height_to_normal(height, strength=3.0)).save(folder / "arch_atlas_n.jpg", quality=88)
    rough.save(folder / "arch_atlas_r.jpg", quality=88)

    # Glossy blue-tinted sky-reflecting architectural glass (128 x 128).
    g = np.zeros((128, 128, 3), dtype="float32")
    gy = np.linspace(0.0, 1.0, 128, dtype="float32")[:, None]
    g[:, :] = np.array([74, 118, 154]) * (1.0 - gy[:, :, None]) + np.array([42, 68, 92]) * gy[:, :, None]
    # Window mullion frame border.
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

    # Four non-overlapping quads avoid depth fighting with the airfield.
    with (folder / "pastures.obj").open("w") as obj:
        obj.write("mtllib surfaces.mtl\no pastures\nusemtl farmland\nvn 0 0 1\n")
        for i, (w, e, s, n) in enumerate([
            (-2400, 2400, -2400, -256), (-2400, 2400, 256, 2400),
            (-2400, -300, -256, 256), (468, 2400, -256, 256),
        ]):
            for x, y in ((w, s), (e, s), (e, n), (w, n)):
                obj.write(f"v {x} {y} .001\nvt {(x + 2400) / 4800:.7f} {(y + 2400) / 4800:.7f}\n")
            ids = [4 * i + j for j in (1, 2, 3, 4)]
            obj.write("f " + " ".join(f"{j}/{j}/1" for j in ids) + "\n")

    vertices, faces = [], []
    segments, rings = 72, 18
    for j in range(rings + 1):
        el = -0.10 + (math.pi / 2 + 0.10) * j / rings
        for i in range(segments + 1):
            az = 2 * math.pi * i / segments
            x, y, z = math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)
            vertices.extend((
                f"v {75 + 5200 * x:.2f} {5200 * y:.2f} {5200 * z:.2f}",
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
        """Axis-aligned or yaw-rotated box UV-mapped into a 4x4 atlas tile (col, row)."""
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


def _woodlot_zones():
    """Consistent forest woodlot centers (cx, cy, rx, ry) shared between ground texture and tree placement."""
    return (
        (-160, 145, 110, 62), (95, 155, 115, 58), (345, 140, 105, 65),
        (-185, -140, 115, 68), (85, -145, 125, 62), (355, -155, 120, 72),
        (-480, 95, 150, 95), (-490, -165, 145, 90), (585, 65, 155, 100),
        (560, -245, 150, 95), (45, 420, 175, 105), (-290, 410, 165, 95),
        (460, 435, 165, 105), (40, -455, 185, 105), (445, -485, 170, 110),
        (-590, 420, 175, 110), (-640, -460, 175, 115), (780, -35, 160, 120),
    )


def _clear_for_tree(x, y, building_boxes):
    """Ensure trees never block the runway, approach corridors, apron, roads, creek, or buildings."""
    if -42 <= x <= 265 and -30 <= y <= 38:
        return False  # Runway + infield safety corridor
    if 2 <= x <= 104 and 8 <= y <= 56:
        return False  # North apron & FBO hangars
    if 128 <= x <= 200 and -62 <= y <= -18:
        return False  # South maintenance apron
    if abs(y - 62) < 9 and -300 <= x <= 470:
        return False  # Main county access road
    if abs(x - _creek_x(y)) < 9.5:
        return False  # Keep creek channel open
    # Village road clearings
    if 135 <= x <= 455 and any(abs(y - yr) < 7.5 for yr in (180, 240, 300)):
        return False
    if 65 <= y <= 335 and any(abs(x - xr) < 7.5 for xr in (160, 245, 330, 415)):
        return False
    if -395 <= x <= -105 and any(abs(y - yr) < 7.5 for yr in (-140, -210, -280)):
        return False
    if -315 <= y <= -95 and any(abs(x - xr) < 7.5 for xr in (-360, -260, -160)):
        return False
    for bx, by, br in building_boxes:
        if (x - bx) ** 2 + (y - by) ** 2 < br * br:
            return False
    return True


def _add_conifer(trunks, conifers, x, y, h, rng):
    """Layered scalloped spruce/pine with textured bark trunk & 4-5 irregular evergreen tiers."""
    lean_x = rng.uniform(-0.025, 0.025) * h
    lean_y = rng.uniform(-0.025, 0.025) * h
    r_trunk = h * 0.036
    # 6-sided tapered bark trunk.
    n_t = 6
    for i in range(n_t):
        a0, a1 = i * math.tau / n_t, (i + 1) * math.tau / n_t
        c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
        p0 = (x + r_trunk * c0, y + r_trunk * s0, 0.0)
        p1 = (x + r_trunk * c1, y + r_trunk * s1, 0.0)
        p2 = (x + lean_x * 0.55 + r_trunk * 0.45 * c1, y + lean_y * 0.55 + r_trunk * 0.45 * s1, h * 0.62)
        p3 = (x + lean_x * 0.55 + r_trunk * 0.45 * c0, y + lean_y * 0.55 + r_trunk * 0.45 * s0, h * 0.62)
        trunks.add_quad(p0, p1, p2, p3, (i / n_t, 0.0), ((i + 1) / n_t, 0.0), ((i + 1) / n_t, 1.0), (i / n_t, 1.0),
                        (c0, s0, 0.0), (c1, s1, 0.0), (c1, s1, 0.0), (c0, s0, 0.0))

    # 4 scalloped bough tiers (alternating star radii give rich evergreen bough silhouette).
    tiers = ((0.18, 0.48, 0.29), (0.36, 0.66, 0.25), (0.54, 0.84, 0.19), (0.72, 1.00, 0.12))
    n_b = 10
    phase0 = rng.uniform(0.0, math.tau)
    for idx, (z0f, z1f, rf) in enumerate(tiers):
        z0, z1 = h * z0f, h * z1f
        cx0, cy0 = x + lean_x * z0f, y + lean_y * z0f
        cx1, cy1 = x + lean_x * z1f, y + lean_y * z1f
        r_base = h * rf
        ph = phase0 + idx * 0.35
        tip = (cx1, cy1, z1)
        ring = []
        for i in range(n_b):
            ang = ph + i * math.tau / n_b
            scallop = 1.12 if (i % 2 == 0) else 0.78
            r = r_base * scallop
            ring.append((cx0 + r * math.cos(ang), cy0 + r * math.sin(ang), z0, math.cos(ang), math.sin(ang)))
        for i in range(n_b):
            j = (i + 1) % n_b
            p0 = ring[i][:3]
            p1 = ring[j][:3]
            n0 = (ring[i][3] * 0.85, ring[i][4] * 0.85, 0.52)
            n1 = (ring[j][3] * 0.85, ring[j][4] * 0.85, 0.52)
            ua, ub = i / n_b, (i + 1) / n_b
            conifers.add_tri(p0, p1, tip, (ua, 0.0), (ub, 0.0), ((ua + ub) * 0.5, 1.0), n0, n1, (0.0, 0.0, 1.0))


def _add_deciduous(trunks, deciduous, x, y, h, rng):
    """Organic multi-lobe deciduous tree (oak/maple/birch/autumn) mapped to 2x2 leaves atlas."""
    r_trunk = h * 0.042
    n_t = 6
    trunk_h = h * 0.44
    for i in range(n_t):
        a0, a1 = i * math.tau / n_t, (i + 1) * math.tau / n_t
        c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
        p0 = (x + r_trunk * c0, y + r_trunk * s0, 0.0)
        p1 = (x + r_trunk * c1, y + r_trunk * s1, 0.0)
        p2 = (x + r_trunk * 0.65 * c1, y + r_trunk * 0.65 * s1, trunk_h)
        p3 = (x + r_trunk * 0.65 * c0, y + r_trunk * 0.65 * s0, trunk_h)
        trunks.add_quad(p0, p1, p2, p3, (i / n_t, 0.0), ((i + 1) / n_t, 0.0), ((i + 1) / n_t, 1.0), (i / n_t, 1.0),
                        (c0, s0, 0.0), (c1, s1, 0.0), (c1, s1, 0.0), (c0, s0, 0.0))

    # Pick one of the 4 quadrants of leaves.jpg (mostly lush greens, ~12% golden autumn accent).
    pick = rng.random()
    col, row = (1, 1) if pick < 0.12 else ((0, 0), (1, 0), (0, 1))[int(pick * 100) % 3]
    u0, u1 = col * 0.5 + 0.02, (col + 1) * 0.5 - 0.02
    v0, v1 = 1.0 - (row + 1) * 0.5 + 0.02, 1.0 - row * 0.5 - 0.02

    # 3 overlapping rounded irregular canopy lobes.
    lobes = [
        (0.0, 0.0, h * 0.72, h * 0.30, h * 0.27),
        (rng.uniform(-0.14, 0.14) * h, rng.uniform(-0.14, 0.14) * h, h * 0.60, h * 0.25, h * 0.22),
        (rng.uniform(-0.14, 0.14) * h, rng.uniform(-0.14, 0.14) * h, h * 0.63, h * 0.24, h * 0.21),
    ]
    n_seg = 7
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
    """Detailed textured building with pitched gable roof, overhanging eaves, windows, and optional chimney."""
    bldg.box_tile(x, y, 0.0, w, d, h, wall_tile, yaw=yaw)
    c, s = math.cos(yaw), math.sin(yaw)

    def pt(lx, ly, lz):
        return (x + lx * c - ly * s, y + lx * s + ly * c, lz)

    # Gable triangles (left & right ends) + overhanging pitched roof slabs.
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
        bldg.box_tile(x + (hy + 0.06) * s, y - (hy + 0.06) * c, 0.0, w * 0.68, 0.14, h * 0.84, door_tile, yaw=yaw)

    if chimney:
        cx_l, cy_l = hx * 0.45, hy * 0.35
        bldg.box_tile(x + cx_l * c - cy_l * s, y + cx_l * s + cy_l * c, h + roof_h * 0.3,
                      0.75, 0.75, roof_h * 0.95 + 0.6, (1, 1), yaw=yaw)

    if windows:
        # Reflective glass windows on front & back facades (plus upper floor if tall).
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
    """Airfield control tower with concrete shaft, catwalk, reflective octagonal glass cab, and roof radar."""
    bldg.box_tile(x, y, 0.0, 6.2, 6.2, 3.2, (3, 1))
    bldg.cylinder_tile(x, y, 3.2, 8.2, 2.35, 1.95, (3, 1), n=8)
    # Observation catwalk deck.
    bldg.cylinder_tile(x, y, 11.2, 0.45, 3.45, 3.45, (1, 3), n=8)
    # Angled glass cab (8 panes flaring outward toward the roof!).
    n = 8
    r_bot, r_top, z_bot, z_top = 2.45, 2.95, 11.65, 14.15
    for i in range(n):
        a0, a1 = i * math.tau / n, (i + 1) * math.tau / n
        c0, s0, c1, s1 = math.cos(a0), math.sin(a0), math.cos(a1), math.sin(a1)
        p0 = (x + r_bot * c0, y + r_bot * s0, z_bot)
        p1 = (x + r_bot * c1, y + r_bot * s1, z_bot)
        p2 = (x + r_top * c1, y + r_top * s1, z_top)
        p3 = (x + r_top * c0, y + r_top * s0, z_top)
        glass.add_quad(p0, p1, p2, p3, (0, 0), (1, 0), (1, 1), (0, 1))
    # Overhanging roof + radar dome + red/white antenna mast.
    bldg.cylinder_tile(x, y, 14.15, 0.55, 3.55, 3.25, (2, 0), n=8)
    bldg.cylinder_tile(x, y, 14.70, 0.90, 1.1, 0.85, (0, 3), n=10)
    bldg.cylinder_tile(x + 1.4, y, 14.70, 3.6, 0.10, 0.05, (3, 2), n=6)


def _add_water_tower(bldg, x, y):
    """Iconic aviation checkered red/white water tower on 4 steel legs."""
    for sx in (-2.4, 2.4):
        for sy in (-2.4, 2.4):
            bldg.box_tile(x + sx, y + sy, 0.0, 0.42, 0.42, 12.2, (1, 3))
    bldg.cylinder_tile(x, y, 11.8, 0.4, 3.6, 3.6, (1, 3), n=14)
    bldg.cylinder_tile(x, y, 12.2, 5.4, 3.4, 3.4, (3, 2), n=16)
    bldg.cylinder_tile(x, y, 17.6, 2.2, 3.5, 0.15, (2, 0), n=16)


def _add_parked_plane(bldg, glass, x, y, yaw=0.0):
    """Static GA high-wing airplane on tricycle landing gear parked on the apron."""
    c, s = math.cos(yaw), math.sin(yaw)

    def off(lx, ly):
        return x + lx * c - ly * s, y + lx * s + ly * c

    bldg.box_tile(*off(0.0, 0.0), 0.72, 6.4, 1.15, 1.18, (0, 3), yaw=yaw)
    bldg.box_tile(*off(0.4, 0.0), 1.88, 1.55, 10.6, 0.18, (0, 3), yaw=yaw)  # high wing
    bldg.box_tile(*off(-2.8, 0.0), 1.45, 0.75, 3.1, 0.12, (0, 3), yaw=yaw)  # h-stab
    bldg.box_tile(*off(-2.8, 0.0), 1.50, 1.05, 0.14, 1.45, (3, 2), yaw=yaw)  # v-fin
    bldg.box_tile(*off(1.6, 0.0), 1.32, 1.2, 1.18, 0.56, (1, 3), yaw=yaw)  # cabin trim
    glass.box_tile(*off(1.75, 0.0), 1.38, 1.05, 1.20, 0.46, (0, 0), yaw=yaw)
    # Tricycle landing gear struts + tires resting on z=0.
    for lx, ly in ((2.3, 0.0), (-0.1, 1.15), (-0.1, -1.15)):
        bldg.box_tile(*off(lx, ly), 0.22, 0.12, 0.12, 0.56, (1, 3), yaw=yaw)
        bldg.box_tile(*off(lx, ly), 0.0, 0.48, 0.18, 0.48, (1, 3), yaw=yaw)
    # Wing struts.
    for sy in (-1.0, 1.0):
        bldg.box_tile(*off(0.4, sy * 1.45), 0.85, 0.10, 1.9, 0.10, (1, 3), yaw=yaw)


def _add_truck(bldg, glass, x, y, yaw=0.0, body_tile=(3, 3)):
    c, s = math.cos(yaw), math.sin(yaw)

    def off(lx, ly):
        return x + lx * c - ly * s, y + lx * s + ly * c

    bldg.box_tile(*off(0.0, 0.0), 0.45, 5.4, 2.1, 1.2, body_tile, yaw=yaw)
    bldg.box_tile(*off(1.4, 0.0), 1.55, 2.1, 2.0, 1.0, body_tile, yaw=yaw)
    glass.box_tile(*off(1.5, 0.0), 1.65, 1.9, 2.04, 0.72, (0, 0), yaw=yaw)
    bldg.box_tile(*off(-1.1, 0.0), 0.45, 3.2, 2.15, 1.55, (0, 3), yaw=yaw)  # cargo / fuel tank
    for lx in (-1.7, 1.7):
        for ly in (-1.02, 1.02):
            bldg.box_tile(*off(lx, ly), 0.0, 0.78, 0.30, 0.78, (1, 3), yaw=yaw)


def _build_mountains(folder):
    """Smooth-shaded 3D layered foothills and snow-capped alpine mountain ring."""
    hills = MeshBuilder("hills")
    seg = 240
    # Two concentric continuous 3D ranges: forested foothills + high alpine peaks.
    ranges = (
        (1850.0, 2500.0, 95.0, 62.0, 0.44, 0.0),    # inner forested foothills (green -> rock)
        (2750.0, 3950.0, 260.0, 165.0, 1.00, 1.7),  # outer alpine peaks (forest -> rock -> snow peaks, sky visible above)
    )
    rings = 7
    for r_inner, r_outer, h_base, h_amp, v_max, phase in ranges:
        grid = []
        for j in range(rings + 1):
            t = j / rings  # 0=inner valley toe, 0.65=crest, 1.0=outer back slope
            # Asymmetric ridge profile peaking at t=0.68.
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
                z = -3.0 + (h_crest + 3.0) * (prof ** 1.15)
                x = 75.0 + r_ring * math.cos(a)
                y = r_ring * math.sin(a)
                u = (i / seg) * 4.0
                # OBJ v=0 maps to bottom of mountains.jpg (forest); v=1 maps to top (snow peaks).
                v = v_max * min(1.0, max(0.0, z / 380.0))
                row_pts.append(((x, y, z), (u, v)))
            grid.append(row_pts)

        # Compute smooth per-vertex normals across the terrain grid.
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


def landscape(folder):
    rng = random.Random(3027)
    _build_mountains(folder)

    bldg = MeshBuilder("buildings")
    glass = MeshBuilder("glass")
    trunks = MeshBuilder("trunks")
    conifers = MeshBuilder("conifers")
    deciduous = MeshBuilder("deciduous")
    building_boxes = []

    def mark_bldg(x, y, r):
        building_boxes.append((x, y, r))

    # --- 1. Airfield Complex (hangars, control tower, water tower, fuel farm, parked aircraft, trucks) ---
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

    # Aviation fuel farm (twin white tanks on concrete pad).
    bldg.box_tile(86, 20, 0.0, 10.5, 6.5, 0.3, (3, 1))
    for fy in (18.4, 21.6):
        bldg.box_tile(86, fy, 0.3, 6.8, 1.9, 1.9, (0, 3))
        bldg.box_tile(86, fy, 2.2, 0.5, 0.5, 0.5, (3, 3))
    mark_bldg(86, 20, 8)

    # Parked GA airplanes & service trucks on apron.
    _add_parked_plane(bldg, glass, 24, 19, yaw=-0.45)
    _add_parked_plane(bldg, glass, 58, 19, yaw=0.20)
    _add_parked_plane(bldg, glass, 140, -34, yaw=1.35)
    _add_truck(bldg, glass, 72, 19, yaw=0.05, body_tile=(3, 3))
    _add_truck(bldg, glass, 36, 47, yaw=1.55, body_tile=(1, 2))
    _add_truck(bldg, glass, 150, -30, yaw=-0.6, body_tile=(0, 3))

    # Red/white windsock mast, runway edge markers, and perimeter fence posts.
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

    # --- 2. Rural Village (North-East & South-West neighborhoods: ~54 varied houses & cottages) ---
    house_walls = [(0, 1), (1, 1), (0, 2), (1, 2), (2, 3)]
    house_roofs = [(2, 1), (2, 2), (2, 0)]
    village_lots = []
    # North Village along streets y=180, 240, 300.
    for row_y in (162, 198, 222, 258, 282, 318):
        for x0 in range(178, 430, 34):
            if any(abs(x0 - xr) < 11 for xr in (160, 245, 330, 415)):
                continue
            village_lots.append((x0 + rng.uniform(-4, 4), row_y + rng.uniform(-3, 3), rng.choice([0.0, math.pi])))
    # South-West Hamlet along streets y=-140, -210, -280.
    for row_y in (-122, -158, -192, -228, -262, -298):
        for x0 in range(-340, -120, 42):
            if any(abs(x0 - xr) < 12 for xr in (-360, -260, -160)):
                continue
            village_lots.append((x0 + rng.uniform(-5, 5), row_y + rng.uniform(-4, 4), rng.choice([0.0, math.pi * 0.5])))

    for idx, (hx, hy, hyaw) in enumerate(village_lots):
        if abs(hx - _creek_x(hy)) < 16:
            continue
        w = rng.uniform(9.0, 14.5)
        d = rng.uniform(7.2, 10.5)
        h = rng.choice([3.6, 4.0, 5.8, 6.4])
        roof_h = rng.uniform(2.0, 3.0)
        wt = house_walls[(idx * 3 + int(abs(hx))) % len(house_walls)]
        rt = house_roofs[(idx + int(abs(hy))) % len(house_roofs)]
        _add_pitched_building(bldg, glass, hx, hy, w, d, h, roof_h, wt, rt, yaw=hyaw, chimney=(idx % 2 == 0))
        mark_bldg(hx, hy, max(w, d) * 0.78)
        # Occasional backyard garage or parked truck.
        if idx % 3 == 0:
            gx, gy = hx + w * 0.72, hy + 2.5
            _add_pitched_building(bldg, glass, gx, gy, 5.5, 4.8, 2.8, 1.3, wt, rt, yaw=hyaw, windows=False)
            mark_bldg(gx, gy, 5.5)

    # --- 3. Scattered Valley Farmsteads (16 farms: red barns, twin steel silos, farmhouses, sheds) ---
    farms = (
        (535, 145), (820, 275), (-620, 180), (225, -610), (-370, -483),
        (680, -340), (-720, -280), (-140, 520), (540, 520), (-580, 510),
        (890, -110), (-880, 45), (120, -380), (410, -290), (-210, 260), (760, 540),
    )
    for fi, (fx, fy) in enumerate(farms):
        yaw = rng.uniform(-0.35, 0.35)
        _add_pitched_building(bldg, glass, fx, fy, 19, 11, 4.8, 3.2, (3, 0), (2, 2), yaw=yaw, door_tile=(1, 0))
        mark_bldg(fx, fy, 15)
        # Galvanized steel grain silos beside barn.
        for s_off in (12.5, 18.2):
            bldg.cylinder_tile(fx + s_off, fy + 2.5, 0.0, 9.2, 2.4, 2.4, (0, 3), n=14)
            bldg.cylinder_tile(fx + s_off, fy + 2.5, 9.2, 2.0, 2.55, 0.18, (2, 0), n=14)
            mark_bldg(fx + s_off, fy + 2.5, 4.5)
        # Farmhouse & equipment shed.
        _add_pitched_building(bldg, glass, fx + 34, fy - 18, 12.5, 9.0, 4.2, 2.3,
                              house_walls[fi % len(house_walls)], house_roofs[fi % len(house_roofs)],
                              yaw=yaw, chimney=True)
        mark_bldg(fx + 34, fy - 18, 11)

    # --- 4. Dense Forests, Treelines, Creek Groves & Village Trees (~2,200+ textured trees!) ---
    tree_spots = []

    def try_tree(x, y, conifer_prob=0.62, h_min=6.5, h_max=15.0):
        if not _clear_for_tree(x, y, building_boxes):
            return
        h = rng.uniform(h_min, h_max)
        tree_spots.append((x, y, h, rng.random() < conifer_prob))

    # (a) Thick scenic airfield perimeter treeline (framing the runway view immediately on launch!).
    for y_band, x0, x1, step in (
        (-40, -140, 320, 7.5), (-58, -180, 360, 7.0), (-82, -220, 420, 8.0),
        (56, -150, 330, 8.5), (78, -200, 420, 7.2), (102, -220, 440, 8.5),
    ):
        for gx in range(x0, x1, int(step)):
            try_tree(gx + rng.uniform(-3.0, 3.0), y_band + rng.uniform(-7.0, 7.0),
                     conifer_prob=0.68, h_min=7.5, h_max=15.5)

    # West approach grove & East end pines (offset outside approach corridor).
    for gx in range(-260, -48, 12):
        for gy in range(-75, 76, 12):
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

    # (b) 18 dense valley woodlots (~1,250 forest trees across +-1000 m!).
    for cx, cy, rx, ry in _woodlot_zones():
        count = int(rx * ry / 145)
        c_prob = 0.78 if (cx + cy) % 2 == 0 else 0.48
        for _ in range(count):
            ang = rng.uniform(0.0, math.tau)
            rad = math.sqrt(rng.random())
            tx = cx + math.cos(ang) * rx * rad
            ty = cy + math.sin(ang) * ry * rad
            try_tree(tx, ty, conifer_prob=c_prob, h_min=7.5, h_max=17.5)

    # (c) Winding tree-lined river corridor along the valley creek.
    for ym in range(-920, 920, 11):
        cx = _creek_x(ym)
        for side in (-1.0, 1.0):
            if rng.random() < 0.80:
                try_tree(cx + side * rng.uniform(11.0, 21.0), ym + rng.uniform(-4.0, 4.0),
                         conifer_prob=0.35, h_min=7.0, h_max=14.5)

    # (d) Hedgerows, village yard trees, and farm windbreaks.
    for fx, fy in farms:
        for i in range(14):
            try_tree(fx - 55 + 8.5 * i, fy + 26 + rng.uniform(-4, 4), conifer_prob=0.72, h_min=7.0, h_max=13.5)
    for hx, hy, _ in village_lots:
        for _ in range(2):
            try_tree(hx + rng.uniform(-14, 14), hy + rng.uniform(-12, 12), conifer_prob=0.30, h_min=6.0, h_max=11.5)

    for tx, ty, th, is_conifer in tree_spots:
        if is_conifer:
            _add_conifer(trunks, conifers, tx, ty, th, rng)
        else:
            _add_deciduous(trunks, deciduous, tx, ty, th, rng)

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
