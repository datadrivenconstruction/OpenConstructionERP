# Generates the multilingual drawing-sheet fixtures used by the OCR accuracy tests:
#   python generate.py   (needs Pillow and numpy; fonts are looked up in C:/Windows/Fonts or /usr/share/fonts)
# Output: <case>.png and expected.json next to this file. Deterministic (fixed seeds).
import json
import math
import os
import random

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIRS = ["C:/Windows/Fonts", "/usr/share/fonts/truetype/noto", "/usr/share/fonts/truetype/dejavu"]


def font(name_options, size):
    for d in FONT_DIRS:
        for n in name_options:
            p = os.path.join(d, n)
            if os.path.exists(p):
                return ImageFont.truetype(p, size, index=0)
    raise SystemExit(f"no font among {name_options}")


LATIN = ["arial.ttf", "DejaVuSans.ttf"]
CASES = {
    "en": (LATIN, ["Ground floor plan", "Scale 1:100", "Wall thickness 200 mm", "Door D-12 900x2100", "Room 101 Office 24.5 m2", "Slab level +3.250", "Notes: all dimensions in mm"]),
    "de": (LATIN, ["Grundriss Erdgeschoss", "Maßstab 1:50", "Deckenhöhe 2,75 m", "Wanddicke 24 cm", "Raum 102 Büro 18,3 m²", "Treppenhaus Stahlbeton C25/30"]),
    "fr": (LATIN, ["Plan du rez-de-chaussée", "Échelle 1/100", "Épaisseur du mur 20 cm", "Hauteur sous plafond 2,50 m", "Local technique 12,4 m²"]),
    "es": (LATIN, ["Planta baja", "Escala 1:100", "Habitación dormitorio 12,5 m²", "Espesor del muro 20 cm", "Cuadro de puertas y ventanas"]),
    "pl": (LATIN, ["Rzut parteru", "Skala 1:50", "Grubość ściany 25 cm", "Pomieszczenie biurowe 21,6 m²", "Wysokość kondygnacji 3,00 m"]),
    "tr": (LATIN, ["Zemin kat planı", "Ölçek 1:100", "Duvar kalınlığı 20 cm", "Ofis odası 24,5 m²", "Kolon ve kiriş detayı"]),
    "ru": (LATIN, ["План первого этажа", "Масштаб 1:100", "Толщина стены 200 мм", "Помещение 101 Офис 24,5 м2", "Отметка перекрытия +3.250", "Железобетонная плита"]),
    "uk": (LATIN, ["План першого поверху", "Масштаб 1:100", "Товщина стіни 200 мм", "Кімната 12 Кабінет 18,2 м2"]),
    "bg": (LATIN, ["План на първия етаж", "Мащаб 1:100", "Дебелина на стената 25 см", "Помещение 5 Офис 16,0 м2"]),
    "el": (LATIN, ["Κάτοψη ισογείου", "Κλίμακα 1:100", "Πάχος τοίχου 20 εκ", "Δωμάτιο γραφείο 24,5 τ.μ."]),
    "ar": (["NotoSansArabic-Regular.ttf", "ARIALUNI.TTF"], ["مخطط الطابق الأرضي", "مقياس الرسم 1:100", "سماكة الجدار 200 مم", "غرفة المكتب 24.5 م٢", "ارتفاع السقف 3.00 م"]),
    "zh": (["ARIALUNI.TTF"], ["首层平面图", "比例 1:100", "墙厚 200 毫米", "房间 办公室 24.5 平方米", "楼板标高 +3.250", "钢筋混凝土结构"]),
    "ja": (["YuGothR.ttc", "ARIALUNI.TTF"], ["1階平面図", "縮尺 1:100", "壁厚 200 mm", "事務室 24.5 m2", "天井高 2.700", "鉄筋コンクリート造"]),
    "ko": (["malgun.ttf", "ARIALUNI.TTF"], ["1층 평면도", "축척 1:100", "벽 두께 200 mm", "사무실 24.5 m2", "천장 높이 2.700", "철근콘크리트 구조"]),
    "th": (["LeelawUI.ttf", "ARIALUNI.TTF"], ["แปลนชั้นหนึ่ง", "มาตราส่วน 1:100", "ความหนาผนัง 200 มม", "ห้องทำงาน 24.5 ตร.ม."]),
    "hi": (["Nirmala.ttc", "ARIALUNI.TTF"], ["भूतल योजना", "पैमाना 1:100", "दीवार की मोटाई 200 मिमी", "कार्यालय कक्ष 24.5 वर्ग मीटर"]),
    "ta": (["Nirmala.ttc"], ["தரை தள திட்டம்", "அளவு 1:100", "சுவர் தடிமன் 200 மிமீ", "அலுவலக அறை 24.5 ச.மீ"]),
    "te": (["Nirmala.ttc"], ["గ్రౌండ్ ఫ్లోర్ ప్లాన్", "స్కేల్ 1:100", "గోడ మందం 200 మిమీ", "కార్యాలయ గది 24.5 చ.మీ"]),
}
# Latin-script cases above take their font from the script; the Cyrillic and Greek ones need glyphs Arial has.


def layout(lines, fonts, seed, W=1800, H=1200):
    rnd = random.Random(seed)
    img = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(img)
    # drawing clutter: walls, grid, hatching, dimension arrows (kept clear of the text boxes below)
    for x in range(120, W - 100, 300):
        d.line([(x, 60), (x, 160)], fill=90, width=2)
    d.rectangle([60, H - 330, W - 60, H - 40], outline=0, width=4)
    d.line([(60, H - 190), (W - 60, H - 190)], fill=0, width=2)
    for x in range(80, W - 80, 24):
        d.line([(x, H - 330), (x + 40, H - 290)], fill=140, width=1)
    placed = []
    y = 200
    for i, text in enumerate(lines):
        f = fonts[i % len(fonts)]
        w = d.textlength(text, font=f)
        x = rnd.randint(80, max(81, int(W - 120 - w)))
        d.text((x, y), text, font=f, fill=0)
        bbox = d.textbbox((x, y), text, font=f)
        placed.append({"text": text, "bbox": list(map(int, bbox)), "angle": 0})
        y += int(f.size * 2.4) + rnd.randint(0, 30)
    return img, placed


def degrade(img, seed, skew=1.4):
    rnd = np.random.default_rng(seed)
    a = img.convert("L").rotate(skew, resample=Image.BICUBIC, fillcolor=255, expand=False)
    a = a.filter(ImageFilter.GaussianBlur(0.9))
    arr = np.asarray(a).astype(np.float32)
    h, w = arr.shape
    yy, xx = np.mgrid[0:h, 0:w]
    shade = 0.78 + 0.22 * (0.5 + 0.5 * np.cos(xx / w * math.pi)) * (0.6 + 0.4 * (yy / h))
    arr = arr * shade + rnd.normal(0, 7, arr.shape) + 12
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr)


def main():
    expected = {}
    sizes = [30, 36, 42, 34]
    for seed, (code, (fontnames, lines)) in enumerate(CASES.items()):
        fonts = [font(fontnames, s) for s in sizes]
        img, placed = layout(lines, fonts, seed + 1)
        img.save(os.path.join(HERE, f"{code}.png"), optimize=True)
        expected[code] = {"file": f"{code}.png", "lines": placed}
    # one degraded scan (skewed, blurred, uneven light, noise) and rotated-text sheets
    fonts = [font(LATIN, s) for s in sizes]
    img, placed = layout(CASES["en"][1], fonts, 99)
    degrade(img, 5).save(os.path.join(HERE, "en_scan.png"), optimize=True)
    expected["en_scan"] = {"file": "en_scan.png", "lines": placed, "skew": 1.4}
    for name, angle in (("en_rot90", 90), ("en_rot180", 180), ("en_rot270", 270)):
        img.rotate(angle, expand=True).save(os.path.join(HERE, f"{name}.png"), optimize=True)
        expected[name] = {"file": f"{name}.png", "lines": placed, "rotated": angle}
    with open(os.path.join(HERE, "expected.json"), "w", encoding="utf-8") as fh:
        json.dump(expected, fh, ensure_ascii=False, indent=1)
    print(len(expected), "cases")


if __name__ == "__main__":
    main()
