# Generates the A0 @ 300 dpi raw grey sheet for ocr.perf.test.ts: python generate_a0.py (writes a0.gray and a0.gray.txt in the cwd).
import numpy as np, random
from PIL import Image, ImageDraw, ImageFont
W,H=14043,9933
im=Image.new('L',(W,H),240); d=ImageDraw.Draw(im)
f=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',44)
random.seed(7)
words=["Wall W-12 thickness 200 mm","Door D-%d 900x2100","Room %d Office 24.5 m2","Slab level +3.250","Scale 1:100","Column C%d 400x400","Beam B-%d 300x600","Grid line %d","Stair S%d riser 175","Window W%d 1200x1500"]
exp=[]
for i in range(260):
    x=random.randint(200,W-1500); y=random.randint(200,H-200)
    t=random.choice(words); t=t%random.randint(1,99) if '%d' in t else t
    d.text((x,y),t,font=f,fill=20); exp.append(t)
for i in range(400):
    x=random.randint(0,W); y=random.randint(0,H)
    d.line((x,y,x+random.randint(-3000,3000),y),fill=60,width=4)
    d.line((x,y,x,y+random.randint(-3000,3000)),fill=60,width=4)
np.asarray(im).tofile('a0.gray'); open('a0.gray.txt','w',encoding='utf-8').write('\n'.join(exp)); print(len(exp))
