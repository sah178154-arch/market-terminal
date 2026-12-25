"""Downloads the models docling reads PDFs with, at exact versions, into data/docling-models. Run by setup.bat."""
import collections
import os
import pickle
import types
import zipfile
from pathlib import Path

os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
import torch  # noqa: E402
from huggingface_hub import snapshot_download  # noqa: E402

from docling.utils.model_downloader import download_models  # noqa: E402

OUT = Path(__file__).parent.parent / "data" / "docling-models"
# page layout, then tables: (name, exact commit, files needed)
MODELS = [("docling-project/docling-layout-heron", "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8", None),
          ("docling-project/docling-models", "fc0f2d45e2218ea24bce5045f58a389aed16dc23", ["model_artifacts/tableformer/*"])]
for repo, commit, files in MODELS:
    print("Downloading", repo, flush=True)
    snapshot_download(repo, revision=commit, allow_patterns=files, local_dir=OUT / repo.replace("/", "--"))
print("Downloading the scanned-page reader", flush=True)  # its version and checksums are fixed by the rapidocr package
download_models(OUT, with_layout=False, with_tableformer=False, with_form_field_classifier=False, with_code_formula=False,
                with_picture_classifier=False, with_rapidocr=True)

# These models come in PyTorch's old file format, which the current PyTorch will not open because such files can hold code.
# Read them with a list of the only things allowed inside (plain numbers), then save them in the new format.
ALLOWED = {("collections", "OrderedDict"): collections.OrderedDict, ("torch._utils", "_rebuild_tensor_v2"): torch._utils._rebuild_tensor_v2,
           ("torch", "FloatStorage"): torch.FloatStorage, ("torch", "LongStorage"): torch.LongStorage}


class NumbersOnly(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) not in ALLOWED:
            raise pickle.UnpicklingError(f"Refused: the model file asks for {module}.{name}")
        return ALLOWED[module, name]


strict = types.ModuleType("strict")
strict.Unpickler, strict.load = NumbersOnly, lambda f, **k: NumbersOnly(f, **k).load()
for file in (OUT / "RapidOcr").glob("*.pth"):
    if not zipfile.is_zipfile(file):
        new = file.with_suffix(".new")
        torch.save(torch.load(file, map_location="cpu", pickle_module=strict, weights_only=False), new)
        torch.load(new, map_location="cpu", weights_only=True)  # must now pass PyTorch's own safety check
        new.replace(file)
        print("Converted", file.name)
for file in (OUT / "RapidOcr").glob("*.onnx"):
    file.unlink()  # a second copy for a program that is not installed
print("Models ready")
