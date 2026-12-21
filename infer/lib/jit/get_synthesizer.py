import torch
from infer.lib.path_compat import torch_load
from infer.lib.model_identity import load_voice_synthesizer


def get_synthesizer(pth_path, device=torch.device("cpu")):
    cpt = torch_load(pth_path, map_location=torch.device("cpu"))
    net_g = load_voice_synthesizer(cpt, is_half=False)
    net_g = net_g.float()
    net_g.eval().to(device)
    net_g.remove_weight_norm()
    return net_g, cpt
