from io import BytesIO
import os
import sys
import traceback
from infer.lib import jit
from infer.lib.feature_protect import protect_features
from infer.lib.model_identity import model_file_signature
from infer.lib.jit.get_synthesizer import get_synthesizer
from time import time as ttime
import queue
import fairseq
import numpy as np
import parselmouth
import pyworld
import scipy.signal as signal
import torch
import torch.nn as nn
import torch.nn.functional as F
from torchaudio.transforms import Resample
from infer.lib.path_compat import read_faiss_index
from tools.cuda_graph import run_cuda_graph

now_dir = os.getcwd()
sys.path.append(now_dir)

from configs.config import Config

# config = Config()

_manager = None


# Harvest splits one block across worker processes; each part takes well under a second.
HARVEST_RESULT_TIMEOUT = 5.0


def manager_dict():
    global _manager
    if _manager is None:
        from multiprocessing import Manager

        _manager = Manager()
    return _manager.dict()

def printt(strr, *args):
    if len(args) == 0:
        print(strr)
    else:
        print(strr % args)


def _extract_hubert_features(model, source, version):
    output_layer = 9 if version == "v1" else 12

    def forward(input_source):
        logits = model.extract_features(
            source=input_source,
            padding_mask=None,
            output_layer=output_layer,
        )[0]
        return model.final_proj(logits) if version == "v1" else logits

    return run_cuda_graph(
        model,
        "fairseq-hubert-%s-layer-%s" % (version, output_layer),
        forward,
        source,
    )


# config.device=torch.device("cpu")########强制cpu测试
# config.is_half=False########强制cpu测试
class RVC:
    def __init__(
        self,
        key,
        formant,
        pth_path,
        index_path,
        index_rate,
        n_cpu,
        inp_q,
        opt_q,
        config: Config,
        last_rvc=None,
        adaptive_f0_runtime=None,
        adaptive_residual_pitch=0.0,
    ) -> None:
        """
        初始化
        """
        try:
            if config.dml == True:

                def forward_dml(ctx, x, scale):
                    ctx.scale = scale
                    res = x.clone().detach()
                    return res

                fairseq.modules.grad_multiply.GradMultiply.forward = forward_dml
            # global config
            self.config = config
            self.inp_q = inp_q
            self.opt_q = opt_q
            # device="cpu"########强制cpu测试
            self.device = config.device
            self.f0_up_key = key
            self.formant_shift = formant
            self.adaptive_f0_runtime = adaptive_f0_runtime
            self.adaptive_residual_pitch = float(adaptive_residual_pitch)
            self.adaptive_f0_last_error = None
            self.f0_min = 50
            self.f0_max = 1100
            self.f0_mel_min = 1127 * np.log(1 + self.f0_min / 700)
            self.f0_mel_max = 1127 * np.log(1 + self.f0_max / 700)
            self.n_cpu = n_cpu
            self.use_jit = self.config.use_jit
            self.is_half = config.is_half
            self.index_path = index_path

            if index_rate != 0:
                self.index = read_faiss_index(index_path)
                if hasattr(self.index, "nprobe"):
                    self.index.nprobe = max(int(self.index.nprobe), 2)
                self.big_npy = self.index.reconstruct_n(0, self.index.ntotal)
                printt("Index search enabled")
            self.pth_path: str = pth_path
            self._model_file_signature = model_file_signature(pth_path)
            self.index_rate = index_rate
            self.cache_pitch: torch.Tensor = torch.zeros(
                1024, device=self.device, dtype=torch.long
            )
            self.cache_pitchf = torch.zeros(
                1024, device=self.device, dtype=torch.float32
            )
            self.infer_count = 0

            self.resample_kernel = {}

            if last_rvc is None:
                models, _, _ = fairseq.checkpoint_utils.load_model_ensemble_and_task(
                    ["assets/hubert/hubert_base.pt"],
                    suffix="",
                )
                hubert_model = models[0]
                hubert_model = hubert_model.to(self.device)
                if self.is_half:
                    hubert_model = hubert_model.half()
                else:
                    hubert_model = hubert_model.float()
                hubert_model.eval()
                self.model = hubert_model
            else:
                self.model = last_rvc.model

            self.net_g: nn.Module = None

            def set_default_model():
                self.net_g, cpt = get_synthesizer(self.pth_path, self.device)
                self.tgt_sr = cpt["config"][-1]
                cpt["config"][-3] = cpt["weight"]["emb_g.weight"].shape[0]
                self.if_f0 = cpt.get("f0", 1)
                self.version = cpt.get("version", "v1")
                if self.is_half:
                    self.net_g = self.net_g.half()
                else:
                    self.net_g = self.net_g.float()

            def set_jit_model():
                jit_pth_path = jit.synthesizer_jit_path(self.pth_path, self.is_half)
                reload = False
                if str(self.device) == "cuda":
                    self.device = torch.device("cuda:0")
                if os.path.exists(jit_pth_path):
                    cpt = jit.load(jit_pth_path)
                    model_device = cpt["device"]
                    if (str(model_device) != str(self.device)
                            or self._model_file_signature is None
                            or cpt.get("source_stamp") != self._model_file_signature[1:]):
                        reload = True
                else:
                    reload = True

                if reload:
                    cpt = jit.synthesizer_jit_export(
                        self.pth_path,
                        "script",
                        None,
                        device=self.device,
                        is_half=self.is_half,
                    )

                self.tgt_sr = cpt["config"][-1]
                self.if_f0 = cpt.get("f0", 1)
                self.version = cpt.get("version", "v1")
                self.net_g = torch.jit.load(
                    BytesIO(cpt["model"]), map_location=self.device
                )
                self.net_g.infer = self.net_g.forward
                self.net_g.eval().to(self.device)

            def set_synthesizer():
                if self.use_jit and not config.dml:
                    if self.is_half and "cpu" in str(self.device):
                        printt(
                            "Use default Synthesizer model. \
                                    Jit is not supported on the CPU for half floating point"
                        )
                        set_default_model()
                    else:
                        set_jit_model()
                else:
                    set_default_model()

            if (last_rvc is None or last_rvc.pth_path != self.pth_path
                    or self._model_file_signature is None
                    or getattr(last_rvc, "_model_file_signature", None) != self._model_file_signature):
                set_synthesizer()
            else:
                self.tgt_sr = last_rvc.tgt_sr
                self.if_f0 = last_rvc.if_f0
                self.version = last_rvc.version
                self.is_half = last_rvc.is_half
                if last_rvc.use_jit != self.use_jit:
                    set_synthesizer()
                else:
                    self.net_g = last_rvc.net_g

            if last_rvc is not None and hasattr(last_rvc, "model_rmvpe"):
                self.model_rmvpe = last_rvc.model_rmvpe
            if last_rvc is not None and hasattr(last_rvc, "model_fcpe"):
                self.device_fcpe = last_rvc.device_fcpe
                self.model_fcpe = last_rvc.model_fcpe
        except Exception:
            printt(traceback.format_exc())
            raise

    def change_key(self, new_key):
        self.f0_up_key = new_key

    def change_formant(self, new_formant):
        self.formant_shift = new_formant

    def change_adaptive_f0_runtime(self, runtime, residual_pitch=0.0):
        self.adaptive_f0_runtime = runtime
        self.adaptive_residual_pitch = float(residual_pitch)
        self.adaptive_f0_last_error = None

    def change_adaptive_residual_pitch(self, residual_pitch):
        self.adaptive_residual_pitch = float(residual_pitch)

    def prepare_index_rate(self, new_index_rate):
        """Build new index data without mutating the model used by audio."""
        if new_index_rate != 0 and self.index_rate == 0:
            index = read_faiss_index(self.index_path)
            if hasattr(index, "nprobe"):
                index.nprobe = max(int(index.nprobe), 2)
            return index, index.reconstruct_n(0, index.ntotal)
        return None

    def apply_index_rate(self, new_index_rate, prepared):
        """Caller holds the processing lock; expensive preparation is complete."""
        if new_index_rate != 0 and self.index_rate == 0:
            if prepared is None:
                raise RuntimeError("Index data was not prepared")
            self.index, self.big_npy = prepared
        elif new_index_rate == 0 and self.index_rate != 0:
            self.index, self.big_npy = None, None
        self.index_rate = new_index_rate

    def change_index_rate(self, new_index_rate):
        self.apply_index_rate(new_index_rate, self.prepare_index_rate(new_index_rate))

    def get_f0_post(self, f0):
        if not torch.is_tensor(f0):
            f0 = torch.from_numpy(f0)
        f0 = f0.float().to(self.device).squeeze()
        f0_mel = 1127 * torch.log(1 + f0 / 700)
        f0_mel[f0_mel > 0] = (f0_mel[f0_mel > 0] - self.f0_mel_min) * 254 / (
            self.f0_mel_max - self.f0_mel_min
        ) + 1
        f0_mel[f0_mel <= 1] = 1
        f0_mel[f0_mel > 255] = 255
        f0_coarse = torch.round(f0_mel).long()
        return f0_coarse, f0

    def get_f0(self, x, f0_up_key, n_cpu, method="harvest", new_frame_count=None):
        n_cpu = int(n_cpu)
        if method == "crepe":
            return self.get_f0_crepe(x, f0_up_key)
        if method == "rmvpe":
            return self.get_f0_rmvpe(x, f0_up_key, new_frame_count)
        if method == "fcpe":
            return self.get_f0_fcpe(x, f0_up_key)
        x = x.cpu().numpy()
        if method == "pm":
            p_len = x.shape[0] // 160 + 1
            f0_min = 65
            l_pad = int(np.ceil(1.5 / f0_min * 16000))
            r_pad = l_pad + 1
            s = parselmouth.Sound(np.pad(x, (l_pad, r_pad)), 16000).to_pitch_ac(
                time_step=0.01,
                voicing_threshold=0.6,
                pitch_floor=f0_min,
                pitch_ceiling=1100,
            )
            assert np.abs(s.t1 - 1.5 / f0_min) < 0.001
            f0 = s.selected_array["frequency"]
            if len(f0) < p_len:
                f0 = np.pad(f0, (0, p_len - len(f0)))
            f0 = f0[:p_len]
            f0 *= pow(2, f0_up_key / 12)
            return self.get_f0_post(f0)
        if n_cpu == 1:
            f0, t = pyworld.harvest(
                x.astype(np.double),
                fs=16000,
                f0_ceil=1100,
                f0_floor=50,
                frame_period=10,
            )
            f0 = signal.medfilt(f0, 3)
            f0 *= pow(2, f0_up_key / 12)
            return self.get_f0_post(f0)
        f0bak = np.zeros(x.shape[0] // 160 + 1, dtype=np.float64)
        length = len(x)
        part_length = 160 * ((length // 160 - 1) // n_cpu + 1)
        n_cpu = (length // 160 - 1) // (part_length // 160) + 1
        ts = ttime()
        res_f0 = manager_dict()
        for idx in range(n_cpu):
            tail = part_length * (idx + 1) + 320
            if idx == 0:
                self.inp_q.put((idx, x[:tail], res_f0, n_cpu, ts))
            else:
                self.inp_q.put(
                    (idx, x[part_length * idx - 320 : tail], res_f0, n_cpu, ts)
                )
        # A worker that died or failed must not leave the audio thread waiting forever
        # (stop() also waits for the processing lock held here).
        deadline = ttime() + HARVEST_RESULT_TIMEOUT
        while 1:
            remaining = deadline - ttime()
            if remaining <= 0:
                # The unfinished parts would stay queued ahead of the next block's.
                hook = getattr(self, "harvest_timeout_hook", None)
                if hook is not None:
                    hook()
                raise RuntimeError("harvest のピッチ抽出が %.0f 秒以内に終わりませんでした。" % HARVEST_RESULT_TIMEOUT)
            try:
                res_ts = self.opt_q.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                continue
            if res_ts == ts:
                break
        f0s = [i[1] for i in sorted(res_f0.items(), key=lambda x: x[0])]
        if len(f0s) < n_cpu or any(f0 is None for f0 in f0s):
            raise RuntimeError("harvest のピッチ抽出に失敗しました。")
        for idx, f0 in enumerate(f0s):
            if idx == 0:
                f0 = f0[:-3]
            elif idx != n_cpu - 1:
                f0 = f0[2:-3]
            else:
                f0 = f0[2:]
            f0bak[part_length * idx // 160 : part_length * idx // 160 + f0.shape[0]] = (
                f0
            )
        f0bak = signal.medfilt(f0bak, 3)
        f0bak *= pow(2, f0_up_key / 12)
        return self.get_f0_post(f0bak)

    def get_f0_crepe(self, x, f0_up_key):
        if "privateuseone" in str(
            self.device
        ):  ###不支持dml，cpu又太慢用不成，拿fcpe顶替
            from configs.compute_backend import UNSUPPORTED_CREPE
            raise ValueError(UNSUPPORTED_CREPE)
        # printt("using crepe,device:%s"%self.device)
        import torchcrepe
        f0, pd = torchcrepe.predict(
            x.unsqueeze(0).float(),
            16000,
            160,
            self.f0_min,
            self.f0_max,
            "full",
            batch_size=512,
            # device=self.device if self.device.type!="privateuseone" else "cpu",###crepe不用半精度全部是全精度所以不愁###cpu延迟高到没法用
            device=self.device,
            return_periodicity=True,
        )
        pd = torchcrepe.filter.median(pd, 3)
        f0 = torchcrepe.filter.mean(f0, 3)
        f0[pd < 0.1] = 0
        f0 *= pow(2, f0_up_key / 12)
        return self.get_f0_post(f0)

    def get_f0_rmvpe(self, x, f0_up_key, new_frame_count=None):
        if hasattr(self, "model_rmvpe") == False:
            from infer.lib.rmvpe import RMVPE

            printt("Loading rmvpe model")
            self.model_rmvpe = RMVPE(
                "assets/rmvpe/rmvpe.pt",
                is_half=self.is_half,
                device=self.device,
                use_jit=self.config.use_jit,
            )
        f0 = self.model_rmvpe.infer_from_audio(x, thred=0.03)
        runtime = self.adaptive_f0_runtime
        if runtime is not None and runtime.is_effective:
            try:
                f0 = runtime.map_numpy(
                    f0,
                    new_frame_count=new_frame_count or len(f0),
                )
            except Exception as exc:
                self.adaptive_f0_last_error = f"{type(exc).__name__}: {exc}"
                self.adaptive_f0_runtime = None
                f0_up_key = self.f0_up_key - self.formant_shift
        f0 *= pow(2, f0_up_key / 12)
        return self.get_f0_post(f0)

    def get_f0_fcpe(self, x, f0_up_key):
        if hasattr(self, "model_fcpe") == False:
            from infer.fcpe import FCPEInfer

            printt("Loading fcpe model")
            self.device_fcpe = self.device
            self.model_fcpe = FCPEInfer(self.device_fcpe)
        f0 = self.model_fcpe.infer(
            x.unsqueeze(0).float(),
            sr=16000,
            decoder_mode="local_argmax",
            threshold=0.006,
        ).squeeze().detach().cpu().numpy()
        f0 *= pow(2, f0_up_key / 12)
        return self.get_f0_post(f0)

    def infer(
        self,
        input_wav: torch.Tensor,
        block_frame_16k,
        skip_head,
        return_length,
        f0method,
    ) -> np.ndarray:
        infer_count = getattr(self, "infer_count", 0)
        report_status = infer_count < 3 or infer_count % 100 == 0
        self.infer_count = infer_count + 1
        t1 = ttime()
        with torch.no_grad():
            if self.config.is_half:
                feats = input_wav.half().view(1, -1)
            else:
                feats = input_wav.float().view(1, -1)
            feats = _extract_hubert_features(self.model, feats, self.version)
            feats = torch.cat((feats, feats[:, -1:, :]), 1)
        t2 = ttime()
        # 子音・息の保護 (same rule as the file pipeline): unvoiced frames keep part of the
        # features from before Index blending. 0.5 = off; only matters while Index is used.
        protect = float(getattr(self, "protect", 0.5))
        protect_feats = None
        if (self.if_f0 == 1 and protect < 0.5 and hasattr(self, "index")
                and self.index_rate != 0):
            protect_feats = feats.clone()
        try:
            if hasattr(self, "index") and self.index_rate != 0:
                npy = feats[0][skip_head // 2 :].cpu().numpy().astype("float32")
                score, ix = self.index.search(npy, k=8)
                valid = ix >= 0
                weight = np.where(valid, np.square(1 / np.maximum(score, 1e-6)), 0)
                weight_sum = weight.sum(axis=1, keepdims=True)
                valid_rows = weight_sum.squeeze(1) > 0
                if valid_rows.any():
                    safe_ix = np.maximum(ix, 0)
                    weight[valid_rows] /= weight_sum[valid_rows]
                    indexed_npy = npy.copy()
                    indexed_npy[valid_rows] = np.sum(
                        self.big_npy[safe_ix[valid_rows]]
                        * np.expand_dims(weight[valid_rows], axis=2),
                        axis=1,
                    )
                    npy = indexed_npy
                    if self.config.is_half:
                        npy = npy.astype("float16")
                    feats[0][skip_head // 2 :] = (
                        torch.from_numpy(npy).unsqueeze(0).to(self.device)
                        * self.index_rate
                        + (1 - self.index_rate) * feats[0][skip_head // 2 :]
                    )
                else:
                    printt("Index search returned no valid neighbors")
            else:
                if report_status:
                    printt("Index search FAILED or disabled")
        except:
            traceback.print_exc()
            printt("Index search FAILED")
        t3 = ttime()
        p_len = input_wav.shape[0] // 160
        factor = pow(2, self.formant_shift / 12)
        return_length2 = int(np.ceil(return_length * factor))
        if self.if_f0 == 1:
            shift = block_frame_16k // 160
            f0_extractor_frame = block_frame_16k + 800
            if f0method == "rmvpe":
                f0_extractor_frame = 5120 * ((f0_extractor_frame - 1) // 5120 + 1) - 160
            adaptive_runtime = self.adaptive_f0_runtime
            adaptive_active = (
                f0method == "rmvpe"
                and adaptive_runtime is not None
                and adaptive_runtime.is_effective
            )
            pitch_key = (
                self.adaptive_residual_pitch if adaptive_active else self.f0_up_key
            )
            pitch, pitchf = self.get_f0(
                input_wav[-f0_extractor_frame:], pitch_key - self.formant_shift,
                self.n_cpu, f0method, new_frame_count=shift
            )
            self.cache_pitch[:-shift] = self.cache_pitch[shift:].clone()
            self.cache_pitchf[:-shift] = self.cache_pitchf[shift:].clone()
            self.cache_pitch[4 - pitch.shape[0] :] = pitch[3:-1]
            self.cache_pitchf[4 - pitch.shape[0] :] = pitchf[3:-1]
            cache_pitch = self.cache_pitch[None, -p_len:]
            cache_pitchf = self.cache_pitchf[None, -p_len:] * return_length2 / return_length
        t4 = ttime()
        feats = F.interpolate(feats.permute(0, 2, 1), scale_factor=2).permute(0, 2, 1)
        feats = feats[:, :p_len, :]
        if protect_feats is not None:
            protect_feats = F.interpolate(
                protect_feats.permute(0, 2, 1), scale_factor=2
            ).permute(0, 2, 1)[:, :p_len, :]
            feats = protect_features(feats, protect_feats, cache_pitchf, protect)
        p_len_tensor = torch.LongTensor([p_len]).to(self.device)
        sid = torch.LongTensor([0]).to(self.device)
        skip_head_value = int(skip_head)
        return_length_value = int(return_length)
        return_length2_value = int(return_length2)
        with torch.no_grad():
            graphable = not getattr(self, "use_jit", False) and hasattr(
                self.net_g, "infer_cuda_graph"
            )
            if self.if_f0 == 1 and graphable:
                infered_audio = run_cuda_graph(
                    self.net_g,
                    "rvc-realtime-f0-%s-%s-%s"
                    % (skip_head_value, return_length_value, return_length2_value),
                    lambda phone, lengths, coarse, continuous, speaker: self.net_g.infer_cuda_graph(
                        phone,
                        lengths,
                        coarse,
                        continuous,
                        speaker,
                        skip_head_value,
                        return_length_value,
                        return_length2_value,
                    ),
                    feats,
                    p_len_tensor,
                    cache_pitch,
                    cache_pitchf,
                    sid,
                )
            elif self.if_f0 == 0 and graphable:
                infered_audio = run_cuda_graph(
                    self.net_g,
                    "rvc-realtime-no-f0-%s-%s-%s"
                    % (skip_head_value, return_length_value, return_length2_value),
                    lambda phone, lengths, speaker: self.net_g.infer_cuda_graph(
                        phone,
                        lengths,
                        speaker,
                        skip_head_value,
                        return_length_value,
                        return_length2_value,
                    ),
                    feats,
                    p_len_tensor,
                    sid,
                )
            else:
                skip_head_tensor = torch.LongTensor([skip_head_value])
                return_length_tensor = torch.LongTensor([return_length_value])
                return_length2_tensor = torch.LongTensor([return_length2_value])
                if self.if_f0 == 1:
                    infered_audio = self.net_g.infer(
                        feats,
                        p_len_tensor,
                        cache_pitch,
                        cache_pitchf,
                        sid,
                        skip_head_tensor,
                        return_length_tensor,
                        return_length2_tensor,
                    )[0]
                else:
                    infered_audio = self.net_g.infer(
                        feats,
                        p_len_tensor,
                        sid,
                        skip_head_tensor,
                        return_length_tensor,
                        return_length2_tensor,
                    )[0]
        infered_audio = infered_audio.squeeze(1).float()
        upp_res = int(np.floor(factor * self.tgt_sr // 100))
        if upp_res != self.tgt_sr // 100:
            if upp_res not in self.resample_kernel:
                self.resample_kernel[upp_res] = Resample(
                    orig_freq=upp_res,
                    new_freq=self.tgt_sr // 100,
                    dtype=torch.float32,
                ).to(self.device)
            resample_input = infered_audio[:, : return_length_value * upp_res]
            infered_audio = run_cuda_graph(
                self.resample_kernel[upp_res],
                "rvc-formant-resample-%s-%s" % (upp_res, return_length_value),
                lambda audio: self.resample_kernel[upp_res](audio),
                resample_input,
            )
        t5 = ttime()
        if report_status:
            printt(
                "Spent time: fea = %.3fs, index = %.3fs, f0 = %.3fs, model = %.3fs",
                t2 - t1,
                t3 - t2,
                t4 - t3,
                t5 - t4,
            )
        return infered_audio.squeeze()
