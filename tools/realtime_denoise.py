import traceback

import torch

from tools.torchgate import TorchGate


class TorchGateDenoiser(torch.nn.Module):
    def __init__(self, sr, n_fft, prop_decrease=0.9):
        super().__init__()
        self.gate = TorchGate(sr=sr, n_fft=n_fft, prop_decrease=prop_decrease)

    def forward(self, audio, noise_reference=None):
        if noise_reference is None:
            noise_reference = audio
        return self.gate(audio.unsqueeze(0), noise_reference.unsqueeze(0)).squeeze(0)


class DeepFilterNetDenoiser(torch.nn.Module):
    def __init__(self, sr, device):
        super().__init__()
        from df.enhance import enhance, init_df

        self.enhance = enhance
        self.model, self.df_state, _ = init_df()
        if int(sr) != int(self.df_state.sr()):
            raise RuntimeError(
                f"DeepFilterNet は {self.df_state.sr()} Hz のみ対応しています。現在の設定: {sr} Hz"
            )
        self.model = self.model.to(device).eval()

    def forward(self, audio, noise_reference=None):
        with torch.no_grad():
            enhanced = self.enhance(self.model, self.df_state, audio.detach().cpu())
        if isinstance(enhanced, torch.Tensor):
            return enhanced.to(device=audio.device, dtype=audio.dtype)
        return torch.as_tensor(enhanced, device=audio.device, dtype=audio.dtype)


def create_realtime_denoiser(sr, n_fft, device, backend="torchgate", prop_decrease=0.9):
    backend = (backend or "torchgate").lower()
    if backend in ("deepfilter", "deepfilternet", "df"):
        try:
            return DeepFilterNetDenoiser(sr=sr, device=device).to(device), "deepfilternet"
        except Exception:
            print("DeepFilterNet の読み込みに失敗したため、TorchGate に切り替えます:")
            print(traceback.format_exc())
    denoiser = TorchGateDenoiser(sr=sr, n_fft=n_fft, prop_decrease=prop_decrease)
    return denoiser.to(device), "torchgate"
