"""Genera l'icona dell'app (png, ico, icns) in assets/."""
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = 1024


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):  # sfumatura blu -> viola
        t = y / S
        gd.line([(0, y), (S, y)], fill=(int(61 + 70 * t), int(123 - 40 * t), int(253 - 20 * t), 255))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([40, 40, S - 40, S - 40], radius=220, fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    # cornice della foto
    d.rounded_rectangle([210, 270, 814, 754], radius=60, fill=(255, 255, 255, 255))
    d.rounded_rectangle([250, 310, 774, 714], radius=34, fill=(40, 60, 120, 255))
    # sole e montagne
    d.ellipse([600, 360, 700, 460], fill=(255, 205, 80, 255))
    d.polygon([(250, 714), (430, 470), (560, 640), (620, 570), (774, 714)], fill=(120, 200, 140, 255))
    d.polygon([(430, 470), (480, 538), (395, 518)], fill=(235, 245, 240, 255))
    return img


if __name__ == "__main__":
    out = os.path.join(ROOT, "assets")
    os.makedirs(out, exist_ok=True)
    img = draw()
    img.resize((512, 512), Image.LANCZOS).save(os.path.join(out, "icon.png"))
    img.save(os.path.join(out, "icon.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                                                   (128, 128), (256, 256)])
    img.save(os.path.join(out, "icon.icns"))
    print("icone create in", out)
