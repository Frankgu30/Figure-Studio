"""Run CraftEditor's SAM 3 service on Windows with a local Meta checkpoint."""

import argparse
from functools import wraps
import importlib.util
import logging
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SERVER = ROOT / ".crafteditor/source/Crafter-main/scripts/sam3_server.py"


def load_service(checkpoint: Path):
    checkpoint = checkpoint.resolve(strict=True)
    import torch
    from sam3.model.sam3_image_processor import Sam3Processor
    from sam3.model_builder import build_sam3_image_model

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable to the SAM 3 Python environment")
    spec = importlib.util.spec_from_file_location("crafteditor_sam3_server", SERVER)
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    logging.basicConfig(level=logging.INFO)
    logging.info("Loading Meta SAM 3 on CUDA from %s", checkpoint)
    service.device = "cuda"
    service.sam3_model = build_sam3_image_model(
        checkpoint_path=str(checkpoint), load_from_HF=False, device="cuda",
        eval_mode=True, enable_segmentation=True,
    )

    class SAM3ProcessorForHTTP(Sam3Processor):
        def _forward_grounding(self, state):
            result = super()._forward_grounding(state)
            # The upstream HTTP handlers serialize these tensors via NumPy.
            result["boxes"] = result["boxes"].float()
            result["scores"] = result["scores"].float()
            return result

    service.sam3_processor = SAM3ProcessorForHTTP(
        model=service.sam3_model, resolution=1008, device="cuda", confidence_threshold=0.3,
    )

    def cuda_inference(route):
        @wraps(route)
        def invoke(*args, **kwargs):
            # SAM 3's vision encoder has BF16 operations. Keep CUDA autocast
            # active for the downstream layers that consume their outputs.
            with torch.inference_mode(), torch.autocast("cuda", dtype=torch.bfloat16):
                return route(*args, **kwargs)
        return invoke

    for endpoint in ("segment", "segment_bbox"):
        service.app.view_functions[endpoint] = cuda_inference(service.app.view_functions[endpoint])
    return service


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    service = load_service(args.checkpoint)
    service.app.run(host="127.0.0.1", port=args.port, threaded=False, debug=False)


if __name__ == "__main__":
    main()
