"""Scarica (una volta sola) i modelli OpenCV per i volti in models/, verificandone l'hash.

Fonte: https://github.com/opencv/opencv_zoo  (YuNet: licenza MIT, SFace: Apache 2.0).
I modelli vengono inclusi nell'app: in uso non serve alcuna connessione."""
import hashlib
import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://github.com/opencv/opencv_zoo/raw/main/models/"
MODELS = {
    "face_detection_yunet_2023mar.onnx": (
        "face_detection_yunet/", "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "face_recognition_sface_2021dec.onnx": (
        "face_recognition_sface/", "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    out_dir = os.path.join(ROOT, "models")
    os.makedirs(out_dir, exist_ok=True)
    for name, (folder, digest) in MODELS.items():
        path = os.path.join(out_dir, name)
        if os.path.exists(path) and sha256(path) == digest:
            print("ok", name)
            continue
        print("scarico", name, flush=True)
        tmp = path + ".part"
        urllib.request.urlretrieve(BASE + folder + name, tmp)
        if sha256(tmp) != digest:
            os.remove(tmp)
            print("ERRORE: hash non corrispondente per", name, file=sys.stderr)
            return 1
        os.replace(tmp, path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
