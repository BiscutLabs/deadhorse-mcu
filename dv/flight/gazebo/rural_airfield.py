"""Build original visual scenery for the interactive field, in the run directory."""
import math
from pathlib import Path
import random
import sys
import xml.etree.ElementTree as ET


def add_visuals(world, folder):
    ET.SubElement(world.find("scene"), "grid").text = "false"
    field = world.find("./model[@name='field']/link")
    for visual in field.findall("visual"):
        field.remove(visual)
    for name, texture in (("ground", "airfield"), ("pastures", "farmland"), ("pad", "helipad"),
                          ("landmarks", None), ("sky", "clouds")):
        visual = ET.SubElement(field, "visual", name="rural_" + name)
        ET.SubElement(visual, "cast_shadows").text = str(name == "landmarks").lower()
        mesh = ET.SubElement(ET.SubElement(visual, "geometry"), "mesh")
        ET.SubElement(mesh, "uri").text = f"{folder}/{name}.obj"
        if texture:
            material = ET.SubElement(visual, "material")
            ET.SubElement(material, "ambient").text = "0.85 0.85 0.85 1"
            ET.SubElement(material, "diffuse").text = "1 1 1 1"
            metal = ET.SubElement(ET.SubElement(material, "pbr"), "metal")
            ET.SubElement(metal, "albedo_map").text = f"{folder}/{texture}.jpg"
            if name == "sky":
                ET.SubElement(metal, "emissive_map").text = f"{folder}/{texture}.jpg"
            ET.SubElement(metal, "metalness").text = "0"
            ET.SubElement(metal, "roughness").text = "0.95"


def textures(folder):
    import numpy as np
    from PIL import Image, ImageDraw

    rng = np.random.default_rng(731)
    def noise(size, cells):
        low = Image.fromarray(rng.integers(0, 256, cells[::-1], dtype="uint8"))
        return np.asarray(low.resize(size, Image.Resampling.BICUBIC), dtype="float32") / 255

    size = (3072, 2048)
    scale = 4  # pixels per metre, west edge -300 m, north edge +256 m
    def pixel(x, y):
        return round((x + 300) * scale), round((256 - y) * scale)
    image = Image.new("RGB", size, (108, 128, 72))
    draw = ImageDraw.Draw(image)
    def rect(x0, y0, x1, y1, color):
        draw.rectangle([pixel(x0, y1), pixel(x1, y0)], fill=color)
    def line(points, color, width):
        draw.line([pixel(x, y) for x, y in points], fill=color, width=max(1, round(width*scale)))
    pasture = [(118,133,70),(133,139,73),(145,139,81),(93,115,65),(154,148,90)]
    # Ploughed and mown parcels, bounded by green verges.
    for row in range(-3, 4):
        for col in range(-4, 7):
            x, y = col*86 + (row % 2)*19, row*63
            color = pasture[(3*col + row) % len(pasture)]
            rect(x, y, x+83, y+60, color)
            for i in range(2, 60, 4):
                line([(x+1,y+i), (x+82,y+i)], tuple(c-7 for c in color), .45)
    rect(-29, -21, 238, 23, (104,132,72))
    for x in range(-27, 236, 8):
        rect(x,-20,x+4,22,(110,138,78))
    road = [(-300,60),(-75,54),(30,56),(75,69),(155,71),(270,48),(468,41)]
    line(road, (115,109,81), 6.4)
    line(road, (175,162,126), 4.8)
    line([(51,56),(51,30),(30,18)], (165,157,132), 4)
    rect(16,13,68,44,(162,158,142))
    rect(-14,-6,225,6,(67,72,70))
    for side in (-1,1):
        line([(-13,side*5.72),(224,side*5.72)], (212,207,180), .14)
        for y in (1.25,2.15,3.05,3.95,4.85):
            for start in (-12,216):
                rect(start,side*y-.17,start+6,side*y+.17,(229,225,204))
    for x in range(9, 205, 10):
        rect(x,-.12,x+4,.12,(221,219,199))
    draw.ellipse([pixel(204.2,2.8),pixel(209.8,-2.8)],outline=(229,203,111),width=2)
    line([(205.6,-1.4),(208.4,1.4)],(239,233,205),.34)
    line([(205.6,1.4),(208.4,-1.4)],(239,233,205),.34)
    # Surface grain and broad tonal variations continue through the markings.
    texture = np.asarray(image, dtype="float32")
    grain = ((noise(size,(55,38))-.5)*16 + (noise(size,(350,220))-.5)*9
             + rng.normal(0,3,size[::-1]).astype("float32"))
    Image.fromarray(np.clip(texture+grain[:,:,None],0,255).astype("uint8")).save(
        folder/"airfield.jpg", quality=91)
    # The conversion circuit travels well beyond the home strip. A second
    # orthophoto-style layer spans the entire GPS bench envelope.
    size_far = (2048,2048)
    far = Image.new("RGB",size_far,(95,113,70))
    brush = ImageDraw.Draw(far)
    parcels = random.Random(84)
    for y in range(-40,2048,68):
        offset = parcels.randrange(72)
        for x in range(-100+offset,2048,96):
            color = parcels.choice(pasture)
            brush.rectangle((x+1,y+1,x+93,y+65),fill=color)
            for k in range(6,65,5):
                brush.line((x+1,y+k,x+93,y+k),fill=tuple(c-7 for c in color))
    for n in range(6):
        road=[(i,round(n*390+55*math.sin(i/260+n))) for i in range(-32,2081,16)]
        brush.line(road, fill=(163,150,118),width=3)
    # A small winding creek cuts across the parcel rows.
    creek=[(round(460+70*math.sin(i/180)+.39*i),i) for i in range(-16,2070,8)]
    brush.line(creek, fill=(71,100,64),width=12)
    brush.line(creek, fill=(95,132,139),width=6)
    broad=(noise(size_far,(240,240))-.5)*12
    Image.fromarray(np.clip(np.asarray(far,dtype="float32")+broad[:,:,None],0,255).astype("uint8")).save(
        folder/"farmland.jpg",quality=92)
    pad = Image.new("RGB",(512,512),(98,104,99))
    d = ImageDraw.Draw(pad)
    d.rectangle((16,16,495,495),outline=(228,203,108),width=7)
    d.ellipse((63,63,449,449),outline=(236,231,204),width=10)
    for x in (173,308):
        d.rectangle((x,156,x+30,356),fill=(237,234,214))
    d.rectangle((185,241,326,270),fill=(237,234,214))
    p = np.asarray(pad,dtype="float32")
    Image.fromarray(np.clip(p+rng.normal(0,4,(512,512,1)),0,255).astype("uint8")).save(folder/"helipad.jpg",quality=94)
    size = (1536,384)
    elevation = np.linspace(1,0,size[1],dtype="float32")[:,None]
    blue = np.array([106,155,202]) + (1-elevation[:,:,None])**2 * np.array([92,59,24])
    cloud = .58*noise(size,(13,6)) + .29*noise(size,(42,13)) + .13*noise(size,(110,38))
    # Blend at the panorama seam and fade into haze at the horizon.
    for i in range(48):
        blend = i/48
        cloud[:,i] = blend*cloud[:,i] + (1-blend)*cloud[:,-1-i]
    opacity = np.clip((cloud-.47)*4.7,0,.93) * np.minimum(1,elevation*9)
    sky = blue*(1-opacity[:,:,None]) + np.array([242,241,229])*opacity[:,:,None]
    Image.fromarray(sky.astype("uint8")).save(folder/"clouds.jpg",quality=91)


def surface_meshes(folder):
    with (folder/"surfaces.mtl").open("w") as mtl:
        for tex in ("airfield","farmland","helipad","clouds"):
            mtl.write(f"newmtl {tex}\nKa 0.85 0.85 0.85\nKd 1 1 1\nKs 0 0 0\nmap_Kd {tex}.jpg\n")
    def plane(name, xmin, xmax, ymin, ymax, z):
        texture = "airfield" if name == "ground" else "helipad"
        (folder/(name+".obj")).write_text(
            f"mtllib surfaces.mtl\no {name}\nusemtl {texture}\n"
            f"v {xmin} {ymin} {z}\nv {xmax} {ymin} {z}\nv {xmax} {ymax} {z}\nv {xmin} {ymax} {z}\n"
            "vt 0 0\nvt 1 0\nvt 1 1\nvt 0 1\nvn 0 0 1\nf 1/1/1 2/2/1 3/3/1\nf 1/1/1 3/3/1 4/4/1\n")
    plane("ground",-300,468,-256,256,.001)
    plane("pad",-3,3,-3,3,.006)
    # Four non-overlapping quads avoid depth fighting with the airfield.
    with (folder/"pastures.obj").open("w") as obj:
        obj.write("mtllib surfaces.mtl\no pastures\nusemtl farmland\nvn 0 0 1\n")
        for i,(w,e,s,n) in enumerate([(-2400,2400,-2400,-256),(-2400,2400,256,2400),
                                      (-2400,-300,-256,256),(468,2400,-256,256)]):
            for x,y in ((w,s),(e,s),(e,n),(w,n)):
                obj.write(f"v {x} {y} .001\nvt {(x+2400)/4800:.7f} {(y+2400)/4800:.7f}\n")
            ids = [4*i+j for j in (1,2,3,4)]
            obj.write("f "+" ".join(f"{j}/{j}/1" for j in ids)+"\n")
    vertices, faces = [], []
    segments, rings = 64, 14
    for j in range(rings+1):
        el = -.12 + (math.pi/2+.12)*j/rings
        for i in range(segments+1):
            az = 2*math.pi*i/segments
            x,y,z = math.cos(el)*math.cos(az),math.cos(el)*math.sin(az),math.sin(el)
            vertices.extend((f"v {75+5200*x:.3f} {5200*y:.3f} {5200*z:.3f}",
                             f"vt {i/segments:.5f} {j/rings:.5f}",f"vn {-x:.5f} {-y:.5f} {-z:.5f}"))
            if j and i:
                a=j*(segments+1)+i+1
                corners = (a,a-segments-1,a-segments-2,a-1)
                faces.append("f "+" ".join(f"{k}/{k}/{k}" for k in corners))
    (folder/"sky.obj").write_text("mtllib surfaces.mtl\no sky\nusemtl clouds\n"+"\n".join(vertices+faces)+"\n")


class Landscape:
    def __init__(self):
        self.vertices, self.faces, self.colors = [], {}, {}

    def face(self, points, color):
        # Faces may share a colour across hundreds of trees. One draw batch
        # per material keeps the landscape cheap to render in the chase view.
        key = "_".join(map(str,color))
        self.colors[key] = color
        base = len(self.vertices)+1
        self.vertices.extend(points)
        faces = self.faces.setdefault(key,[])
        faces.extend((base,base+i,base+i+1) for i in range(1,len(points)-1))

    def box(self, x,y,z, dx,dy,dz, color):
        ring = [(x-dx/2,y-dy/2),(x+dx/2,y-dy/2),(x+dx/2,y+dy/2),(x-dx/2,y+dy/2)]
        bottom, top = [[(a,b,c) for a,b in ring] for c in (z,z+dz)]
        self.face(top,color)
        for i in range(4):
            j=(i+1)%4
            self.face([bottom[i],bottom[j],top[j],top[i]],color)

    def frustum(self,x,y,z,h,r0,r1,color,n=10):
        ring = [(math.cos(i*2*math.pi/n),math.sin(i*2*math.pi/n)) for i in range(n)]
        a,b=[[(x+r*xx,y+r*yy,zz) for xx,yy in ring] for r,zz in ((r0,z),(r1,z+h))]
        for i in range(n):
            j=(i+1)%n
            self.face([a[i],a[j],b[j],b[i]] if r1 else [a[i],a[j],b[j]],color)
        if r1: self.face(b,color)

    def shed(self,x,y,width,depth,h,wall,roof):
        self.box(x,y,0,width,depth,h,wall)
        for s in (-1,1):
            end=x+s*(width/2+.25)
            gable=[(end,y-depth/2,h),(end,y+depth/2,h),(end,y,h+2.4)]
            self.face(gable if s==1 else gable[::-1],wall)
            edge=y+s*(depth/2+.4)
            half=[(x-width/2-.4,edge,h-.1),(x+width/2+.4,edge,h-.1),
                  (x+width/2+.4,y,h+2.45),(x-width/2-.4,y,h+2.45)]
            self.face(half if s==-1 else half[::-1],roof)
        front=y-depth/2-.06
        self.box(x,front,0,width*.72,.12,h*.87,(67,79,81))
        for i in range(1,8):
            self.box(x,front-.08,i*h*.10,width*.72,.06,.055,(128,139,137))
        for side in (-1,1):
            self.box(x+side*width*.42,front,h*.57,width*.08,.15,h*.17,(138,176,185))

    def write(self,folder):
        with (folder/"landmarks.obj").open("w") as obj:
            obj.write("mtllib landmarks.mtl\n")
            for x,y,z in self.vertices: obj.write(f"v {x:.3f} {y:.3f} {z:.3f}\n")
            normal_id = 0
            for key,faces in self.faces.items():
                obj.write(f"o scenery_{key}\nusemtl {key}\ns off\n")
                for a,b,c in faces:
                    p,q,r = (self.vertices[index-1] for index in (a,b,c))
                    x,y,z = (q[i]-p[i] for i in range(3))
                    u,v,w = (r[i]-p[i] for i in range(3))
                    nx,ny,nz = y*w-z*v,z*u-x*w,x*v-y*u
                    length = math.hypot(nx,ny,nz)
                    if length:
                        normal_id += 1
                        obj.write(f"vn {nx/length:.5f} {ny/length:.5f} {nz/length:.5f}\n")
                        obj.write(f"f {a}//{normal_id} {b}//{normal_id} {c}//{normal_id}\n")
        with (folder/"landmarks.mtl").open("w") as mtl:
            for key,color in self.colors.items():
                rgb=" ".join(f"{c/255:.4f}" for c in color)
                mtl.write(f"newmtl {key}\nKa {rgb}\nKd {rgb}\nKs 0.03 0.03 0.03\nNs 8\n\n")


def landscape(folder):
    scene = Landscape()
    rng = random.Random(3027)
    # Overlapping ridges enclose the view through a full turn.
    for r,base,amplitude,color in [(3550,435,195,(144,166,175)),(2800,240,135,(127,151,151)),
                                   (2220,105,83,(109,139,112))]:
        def contour(a):
            height=base+amplitude*(.46*math.sin(3*a+r)+.29*math.cos(7*a-r)+.21*math.sin(13*a))
            return (85+r*math.cos(a),r*math.sin(a),height)
        for i in range(104):
            a,b=[i0*math.tau/104 for i0 in (i,i+1)]
            p,q=contour(a),contour(b)
            lo=lambda a:(85+(r-400)*math.cos(a),(r-400)*math.sin(a),-2)
            scene.face([lo(a),p,q,lo(b)],color)
    scene.shed(40,32,24,15,5,(182,184,160),(96,118,120))
    scene.shed(66,43,13,9,4,(149,75,57),(87,88,80))
    scene.shed(156,-45,18,11,4.2,(159,83,64),(87,91,87))
    for x,y in ((535,145),(820,275),(-620,180),(225,-610),(-370,-483)):
        scene.shed(x,y,18,10,4,(151,86,67),(93,105,103))
        scene.shed(x+33,y-18,13,9,3.6,(174,166,132),(109,121,113))
        for i in range(14):
            tx,ty=x-65+9*i,y+28+rng.uniform(-3,3)
            h=rng.uniform(6,11)
            scene.frustum(tx,ty,0,h*.55,.32,.21,(97,80,56),6)
            scene.frustum(tx,ty,h*.27,h*.73,h*.27,0,(82,105,69),9)
    for x in (174,180):
        scene.frustum(x,-43,0,8,2.5,2.5,(169,177,169),16)
        scene.frustum(x,-43,8,1.7,2.7,.22,(118,133,135),16)
        for z in (1,3,5,7): scene.frustum(x,-43,z,.10,2.54,2.54,(128,142,141),16)
    # Red/white airfield mast, crosswind marker and fence furnish near-field scale.
    for i in range(6):
        scene.frustum(14,10,i*.8,.8,.11,.11,(203,91,58) if i%2 else (227,223,196))
    for i in range(4):
        scene.box(14+i*.34,10,4.68-i*.055,.35,.36-i*.063,.32-i*.058,
                  (225,104,54) if i%2==0 else (234,230,207))
    for y in (-15,18):
        for x in range(-12,225,12):
            scene.box(x,y,0,.16,.16,.79,(155,141,108))
    for x in range(-12,225,12):
        for y in (-6.7,6.7):
            scene.frustum(x,y,0,.30,.08,.07,(184,163,100),6)
    greens=[(68,98,55),(77,106,63),(89,114,65),(64,96,71),(98,120,69)]
    for row, (start,end,y,step) in enumerate([(-130,295,83,7),(-120,270,-66,9),
                                               (-90,300,135,8),(-145,275,-138,8)]):
        for j,x0 in enumerate(range(start,end,step)):
            x,y0=x0+rng.uniform(-2,2),y+rng.uniform(-5,5)
            h=rng.uniform(5,11)
            scene.frustum(x,y0,0,h*.60,h*.045,h*.025,(97,80,56),6)
            color=greens[(j+row)%len(greens)]
            if j%3:
                for z,rad in ((.22,.30),(.42,.25),(.62,.18)):
                    scene.frustum(x,y0,h*z,h*(1-z),h*rad,0,color,8)
            else:
                scene.frustum(x,y0,h*.36,h*.28,h*.12,h*.34,color,9)
                scene.frustum(x,y0,h*.64,h*.25,h*.34,h*.21,color,9)
                scene.frustum(x,y0,h*.89,h*.13,h*.21,0,color,9)
    scene.write(folder)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(exist_ok=True)
    textures(folder)
    surface_meshes(folder)
    landscape(folder)
